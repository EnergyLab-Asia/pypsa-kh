"""Cambodia's hydro plants, the cascades they form, and where each cascade reaches the Mekong.

Writes an interactive map (open it in any browser) and the table behind it:

    input_analysis/hydro_cascades.html
    input_analysis/hydro_cascades.csv

How the cascades are found, from the GloFAS v4 river network alone (no table of who is upstream
of whom is needed):

1. Rivers. GloFAS gives every 0.05 degree cell its drain direction (where its water goes next)
   and its upstream area. Every cell is given a river: at each confluence the branch with the
   larger upstream area keeps its river, and the smaller branch's river ends there. So the
   Srepok, the Sesan and the Sekong are three rivers, although all three meet the Mekong at
   Stung Treng.
2. Plants. Each plant is put on the largest river cell within one cell of its coordinates, then
   followed downstream, cell by cell, until it reaches the Mekong main stem (upstream area over
   MEKONG_KM2) or the sea.
3. Parts and systems. A part is a river with one or more plants on it: the plants of one part
   pass water to each other in a row. A system is every part whose water reaches the Mekong (or
   the sea) at the same point.

Plants: the WRI / Open Development Cambodia list (all 75 Cambodian hydro schemes, with status),
with the newer status of GEM's Global Integrated Power Tracker (September 2026) where GEM has the
plant. Plants in Laos and Vietnam whose water flows through Cambodia are added from GEM.

Run (env pypsa_eskom, which has folium and geopandas):
    python src/tools/hydro_cascades_map.py
"""

import math
import sys
from collections import Counter
from pathlib import Path

import folium
import geopandas as gpd
import numpy as np
import pandas as pd
from branca.element import Element

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glofas_rivers import RiverNetwork  # noqa: E402  (the shared GloFAS network, fixed_data/raw/glofas)

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "input_analysis"

WRI_PLANTS = ROOT / "fixed_data" / "raw" / "hydro" / "wri_odc_cambodia_power_plants.csv"
GEM_PLANTS = ROOT / "fixed_data" / "raw" / "plants" / "gipt_2026_09_la_kh_th_vn.csv"
CAMBODIA = ROOT / "fixed_data" / "raw" / "boundaries" / "gadm41_KHM.gpkg"

# The area traced: Cambodia, and the headwaters in Laos and Vietnam that drain into it
SOUTH, NORTH = 8.0, 17.5
WEST, EAST = 100.5, 109.5

MEKONG_KM2 = 400_000          # as in glofas_rivers: over this upstream area is the Mekong main stem
BACKGROUND_KM2 = 3_000        # rivers drawn in grey behind the cascades


# Places on the Mekong, to name the point where a system joins it
MEKONG_PLACES = {
    "Pakse": (15.12, 105.80),
    "Stung Treng": (13.52, 105.97),
    "Sambor": (12.78, 105.96),
    "Kratie": (12.49, 106.02),
    "Kampong Cham": (12.00, 105.46),
    "Phnom Penh": (11.56, 104.93),
    "Neak Loeung": (11.26, 105.28),
}

# Colours for the parts: distinct, readable on a light base map (cycled if there are more parts)
PART_COLOURS = [
    "#1F77B4", "#D62728", "#2CA02C", "#9467BD", "#FF7F0E", "#17BECF", "#8C564B", "#E377C2",
    "#BCBD22", "#393B79", "#AD494A", "#637939", "#7B4173", "#3182BD", "#E6550D", "#31A354",
    "#756BB1", "#636363", "#843C39", "#8CA252", "#CE6DBD", "#6B6ECF", "#BD9E39", "#E7969C",
]


# =====================================================================================================
# The river network
# =====================================================================================================
# =====================================================================================================
# The plants
# =====================================================================================================
def gem_hydro():
    gem = pd.read_csv(GEM_PLANTS, low_memory=False)
    gem = gem[gem["Type"] == "hydropower"].copy()
    gem["name"] = gem["Plant / Project name"].str.replace(" hydroelectric plant", "", regex=False)
    gem["key"] = gem["name"].map(name_key)
    return gem


def name_key(name):
    """A loose key for matching plant names across lists: lower case, letters and digits only."""
    text = str(name).lower()
    for word in ["hydroelectric plant", "hydropower", "hydro", "dam", "project", "power", "plant"]:
        text = text.replace(word, " ")
    for numeral, arabic in [(" iii", " 3"), (" ii", " 2"), (" iv", " 4"), (" i", " 1")]:
        if text.rstrip().endswith(numeral.strip()) or (numeral + " ") in text:
            text = text.replace(numeral, arabic)
    return "".join(character for character in text if character.isalnum())


def cambodian_plants(gem):
    """The WRI / ODC hydro list, with GEM's status where GEM has the plant."""
    wri = pd.read_csv(WRI_PLANTS)
    wri = wri[wri["subtype"] == "Hydro"].copy()
    gem_kh = gem[gem["Country/area"] == "Cambodia"].set_index("key")

    rows = []
    for _, plant in wri.iterrows():
        key = name_key(plant["project name"])
        status = str(plant["current status"])
        status_source = "WRI / ODC"
        river_name = None
        if key in gem_kh.index:
            match = gem_kh.loc[key]
            if isinstance(match, pd.DataFrame):
                match = match.iloc[0]
            status = str(match["Status"])
            status_source = "GEM Sep 2026"
            river_name = match["River / Watercourse (hydropower only)"]
        rows.append({
            "plant": plant["project name"],
            "country": "Cambodia",
            "mw": pd.to_numeric(plant["capacity (mw)"], errors="coerce"),
            "status": status,
            "status_source": status_source,
            "latitude": float(plant["latitude"]),
            "longitude": float(plant["longitude"]),
            "basin": plant["tributary"],
            "river_name": river_name if isinstance(river_name, str) else None,
            "province": plant["province/state"],
        })
    return pd.DataFrame(rows)


def foreign_plants(gem):
    """GEM's hydro plants in Laos and Vietnam inside the traced area (kept if their water reaches
    Cambodia; that is checked after tracing)."""
    inside = gem[gem["Country/area"].isin(["Laos", "Vietnam"])].copy()
    inside = inside[inside["Latitude"].between(SOUTH, NORTH) & inside["Longitude"].between(WEST, EAST)]
    inside = inside[~inside["Status"].astype(str).str.startswith("cancelled")]
    # GEM lists some plants by unit; keep one row per plant, with the plant's total MW
    grouped = inside.groupby(["name", "Country/area"], as_index=False).agg(
        mw=("Capacity (MW)", "sum"),
        status=("Status", "first"),
        latitude=("Latitude", "first"),
        longitude=("Longitude", "first"),
        river_name=("River / Watercourse (hydropower only)", "first"),
        province=("Subnational unit (state, province)", "first"),
    )
    return pd.DataFrame({
        "plant": grouped["name"],
        "country": grouped["Country/area"],
        "mw": grouped["mw"],
        "status": grouped["status"].astype(str),
        "status_source": "GEM Sep 2026",
        "latitude": grouped["latitude"],
        "longitude": grouped["longitude"],
        "basin": None,
        "river_name": grouped["river_name"],
        "province": grouped["province"],
    })


def status_group(status):
    """Four groups for the map: operating, construction, planned, shelved."""
    status = status.lower()
    if status.startswith("operat"):
        return "operating"
    if "construction" in status and "pre" not in status:
        return "construction"
    if status.startswith(("postpon", "cancel", "shelved", "mothball")):
        return "shelved"
    return "planned"


# =====================================================================================================
# Tracing plants into parts and systems
# =====================================================================================================
def nearest_mekong_place(lat, lon):
    distances = {name: math.hypot(lat - place[0], lon - place[1]) for name, place in MEKONG_PLACES.items()}
    return min(distances, key=distances.get)


def trace_plants(network, plants, cambodia_shape):
    """Put every plant on the network and follow it down; keep foreign plants that pass Cambodia."""
    records = []
    paths = {}
    for index, plant in plants.iterrows():
        start = network.snap(plant["latitude"], plant["longitude"])
        path, (ending, end_cell) = network.trace(start)
        end_lat, end_lon = network.position(end_cell)

        if network.area_km2[start] >= MEKONG_KM2:
            system = "Mekong main stem"
            river = "mekong"
        elif ending == "mekong":
            system = f"Mekong at {nearest_mekong_place(end_lat, end_lon)}"
            river = int(network.river[start])
        else:
            system = f"Sea outlet at {end_lat:.2f} N, {end_lon:.2f} E"
            river = int(network.river[start])

        passes_cambodia = plant["country"] == "Cambodia" or any(
            cambodia_shape.contains(point_of(network.position(cell))) for cell in path[::5])
        if not passes_cambodia:
            continue

        record = plant.to_dict()
        record.update({
            "river_id": river,
            "system": system,
            "upstream_area_km2": round(float(network.area_km2[start])),
            "snapped_latitude": network.position(start)[0],
            "snapped_longitude": network.position(start)[1],
            "outlet_latitude": end_lat,
            "outlet_longitude": end_lon,
            "status_group": status_group(plant["status"]),
        })
        records.append(record)
        paths[len(records) - 1] = path
    return pd.DataFrame(records), paths


def point_of(position):
    from shapely.geometry import Point
    return Point(position[1], position[0])


def name_parts(table):
    """Name each part (river) from its plants: GEM's river name, else the basin, else the largest plant.

    Two parts that would get the same name are told apart by their largest plant.
    """
    names = {}
    for river, plants in table.groupby("river_id"):
        if river == "mekong":
            names[river] = "Mekong main stem"
            continue
        # the river name most of its plants carry; if the lowest plant's river has another name the
        # part continues under it below a confluence (Lower Sesan 2 is on the Sesan, just below
        # where the larger Srepok joins it)
        by_area = plants.sort_values("upstream_area_km2")
        river_names = [name for name in by_area["river_name"] if isinstance(name, str)]
        basins = [basin for basin in plants["basin"] if isinstance(basin, str)]
        if river_names:
            label = Counter(river_names).most_common(1)[0][0]
            lowest = by_area["river_name"].iloc[-1]
            if isinstance(lowest, str) and lowest != label:
                label = f"{label} (continues as {lowest})"
        elif basins:
            label = Counter(basins).most_common(1)[0][0]
        else:
            label = f"river of {plants.sort_values('mw', ascending=False)['plant'].iloc[0]}"
        names[river] = label

    counts = Counter(names.values())
    for river, label in list(names.items()):
        if counts[label] > 1:
            largest = table[table["river_id"] == river].sort_values("mw", ascending=False)["plant"].iloc[0]
            names[river] = f"{label} (branch of {largest})"
    return names


def part_reaches(network, table, paths):
    """For each part, the river cells its plants' water runs along while still on that river."""
    reaches = {}
    for index, plant in table.iterrows():
        river = plant["river_id"]
        if river == "mekong":
            continue
        cells = [cell for cell in paths[index] if network.river[cell] == river]
        reaches.setdefault(river, set()).update(cells)
    return reaches


# =====================================================================================================
# The map
# =====================================================================================================
def segments(network, cells):
    """Short lines from each cell to the next one down, as [[lat, lon], [lat, lon]] pairs."""
    lines = []
    for cell in cells:
        below = network.downstream(cell)
        if below is None:
            continue
        lines.append([list(network.position(cell)), list(network.position(below))])
    return lines


def background_rivers(network):
    big = np.argwhere(network.area_km2 >= BACKGROUND_KM2)
    rivers = []
    mekong = []
    for row, column in big:
        cell = (int(row), int(column))
        (mekong if network.area_km2[cell] >= MEKONG_KM2 else rivers).append(cell)
    return segments(network, rivers), segments(network, mekong)


def marker_radius(mw):
    """Circle radius in pixels: area in proportion to MW, capped so the Mekong schemes do not hide
    the rivers around them."""
    if not mw or np.isnan(mw):
        return 3
    return min(30.0, max(3.0, 1.0 * math.sqrt(mw)))


STATUS_STYLE = {
    "operating": {"fill_opacity": 0.9, "dash_array": None, "label": "operating (filled)"},
    "construction": {"fill_opacity": 0.55, "dash_array": None, "label": "under construction (half filled)"},
    "planned": {"fill_opacity": 0.12, "dash_array": None, "label": "planned or announced (ring)"},
    "shelved": {"fill_opacity": 0.0, "dash_array": "3,3", "label": "postponed or cancelled (dashed ring)"},
}


def build_map(network, table, paths, part_names, cambodia_shape):
    # Esri's light grey canvas needs no key (CartoDB's tiles now do); OpenStreetMap as an option
    view = folium.Map(location=[12.9, 105.3], zoom_start=7, tiles=None, control_scale=True)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", show=False).add_to(view)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        attr="Tiles &copy; Esri, HERE, Garmin, &copy; OpenStreetMap contributors",
        name="Light grey (Esri)",
        show=True,
    ).add_to(view)

    folium.GeoJson(
        cambodia_shape.__geo_interface__,
        name="Cambodia border",
        style_function=lambda feature: {"color": "#000000", "weight": 1.5, "fill": False},
    ).add_to(view)

    rivers, mekong = background_rivers(network)
    background = folium.FeatureGroup(name="Rivers (GloFAS, over 3,000 km² upstream)", show=True)
    folium.PolyLine(rivers, color="#A9C3DD", weight=1.2, opacity=0.8).add_to(background)
    folium.PolyLine(mekong, color="#4F81BD", weight=4, opacity=0.9, tooltip="Mekong main stem").add_to(background)
    background.add_to(view)

    reaches = part_reaches(network, table, paths)
    rivers_in_order = (table[table["river_id"] != "mekong"]
                       .groupby("river_id")["mw"].sum().sort_values(ascending=False).index.tolist())
    colours = {river: PART_COLOURS[i % len(PART_COLOURS)] for i, river in enumerate(rivers_in_order)}
    colours["mekong"] = "#000000"

    # one layer per system, holding its parts' reaches, its plants and its junction with the Mekong
    systems = (table.groupby("system")["mw"].sum().sort_values(ascending=False).index.tolist())
    for system in systems:
        in_system = table[table["system"] == system]
        total_mw = in_system["mw"].sum()
        layer = folium.FeatureGroup(name=f"{system}: {len(in_system)} plants, {total_mw:,.0f} MW")

        for river in in_system["river_id"].unique():
            if river == "mekong":
                continue
            plants_here = in_system[in_system["river_id"] == river]
            tooltip = (f"{part_names[river]}: {len(plants_here)} plants, "
                       f"{plants_here['mw'].sum():,.0f} MW")
            folium.PolyLine(segments(network, reaches.get(river, [])), color=colours[river],
                            weight=3.5, opacity=0.95, tooltip=tooltip).add_to(layer)

        if not system.startswith("Mekong main stem"):
            outlet = in_system.iloc[0]
            folium.RegularPolygonMarker(
                location=[outlet["outlet_latitude"], outlet["outlet_longitude"]],
                number_of_sides=4, radius=7, rotation=45, color="#000000", weight=1.5,
                fill=True, fill_color="#FFFFFF", fill_opacity=1,
                tooltip=f"Where the system joins: {system}",
            ).add_to(layer)

        for _, plant in in_system.sort_values("mw", ascending=False).iterrows():
            style = STATUS_STYLE[plant["status_group"]]
            mw_text = "MW not given" if pd.isna(plant["mw"]) else f"{plant['mw']:,.0f} MW"
            popup = (
                f"<b>{plant['plant']}</b> ({plant['country']})<br>"
                f"{mw_text}, {plant['status']} <i>({plant['status_source']})</i><br>"
                f"Part: <b>{part_names[plant['river_id']]}</b><br>"
                f"System: {system}<br>"
                f"Basin (WRI / ODC): {plant['basin'] if isinstance(plant['basin'], str) else '-'}<br>"
                f"Upstream area at the plant (GloFAS): {plant['upstream_area_km2']:,} km²"
            )
            folium.CircleMarker(
                location=[plant["latitude"], plant["longitude"]],
                radius=marker_radius(plant["mw"]),
                color=colours[plant["river_id"]] if plant["country"] == "Cambodia" else "#555555",
                weight=2 if plant["country"] == "Cambodia" else 1.5,
                fill=True,
                fill_color=colours[plant["river_id"]],
                fill_opacity=style["fill_opacity"],
                dash_array=style["dash_array"],
                tooltip=f"{plant['plant']}, {mw_text}, {plant['status']}",
                popup=folium.Popup(popup, max_width=320),
            ).add_to(layer)
        layer.add_to(view)

    folium.LayerControl(collapsed=False).add_to(view)
    view.get_root().html.add_child(Element(legend_html(table, part_names, colours)))
    return view


def legend_html(table, part_names, colours):
    """A collapsible legend: how to read the map, then each system with its parts beneath it."""
    systems = []
    system_order = table.groupby("system")["mw"].sum().sort_values(ascending=False).index
    for system in system_order:
        in_system = table[table["system"] == system]
        parts = (in_system.groupby("river_id")
                 .agg(mw=("mw", "sum"), plants=("plant", "count"),
                      cambodian=("country", lambda c: int((c == "Cambodia").sum())))
                 .sort_values("mw", ascending=False))
        part_rows = []
        for river, part in parts.iterrows():
            foreign = part["plants"] - part["cambodian"]
            foreign_text = f", {foreign} in Laos or Vietnam" if foreign else ""
            part_rows.append(
                f"<div style='margin-left:10px'><span style='display:inline-block;width:18px;height:4px;"
                f"background:{colours[river]};vertical-align:middle;margin-right:6px'></span>"
                f"{part_names[river]}: {part['plants']} plants{foreign_text}, {part['mw']:,.0f} MW</div>")
        systems.append(
            f"<details><summary><b>{system}</b>: {len(in_system)} plants, "
            f"{in_system['mw'].sum():,.0f} MW, {len(parts)} parts</summary>{''.join(part_rows)}</details>")

    status_rows = "".join(f"<div>{style['label']}</div>" for style in STATUS_STYLE.values())
    return f"""
    <div style="position: fixed; bottom: 18px; left: 18px; z-index: 9999; background: white;
                padding: 10px 12px; border: 1px solid #999; border-radius: 4px; max-height: 70vh;
                overflow-y: auto; font: 12px Calibri, Arial, sans-serif; max-width: 420px;">
      <details open><summary style="font-size: 14px; font-weight: bold; color: #1F497D;">
        Cambodia's hydro cascades</summary>
      <div style="margin: 4px 0 6px 0;">A <b>part</b> is one river and the plants on it, which pass
        water to each other in a row: at each confluence the larger river keeps its part, so the
        Sesan, Srepok and Sekong are separate parts. A <b>system</b> is every part that reaches the
        Mekong, or the sea, at the same point (white diamond). Circle area is capacity (capped for
        the largest); grey-edged circles are in Laos or Vietnam. Click a plant for details; switch
        systems on and off at the top right.</div>
      <div style="margin-bottom: 6px;">{status_rows}</div>
      <div style="margin-bottom: 2px; font-weight: bold;">Systems (click to see their parts)</div>
      {''.join(systems)}
      <div style="margin-top: 6px; color: #777;">Plants: WRI / Open Development Cambodia; status, and
        the plants in Laos and Vietnam: GEM Global Integrated Power Tracker, Sep 2026. Rivers: GloFAS
        v4 drain directions and upstream area (0.05&deg;). Each plant is put on the largest river
        within ~5 km, so a small dam beside a big river can be shown on the big river; the popup
        gives the upstream area used.</div>
      </details>
    </div>"""


# =====================================================================================================
def main():
    sys.stdout.reconfigure(encoding="utf-8")
    OUTPUT.mkdir(parents=True, exist_ok=True)

    print("reading the river network ...", flush=True)
    network = RiverNetwork()
    cambodia_shape = gpd.read_file(CAMBODIA, layer="ADM_ADM_0").to_crs(4326).geometry.union_all()

    gem = gem_hydro()
    plants = pd.concat([cambodian_plants(gem), foreign_plants(gem)], ignore_index=True)
    table, paths = trace_plants(network, plants, cambodia_shape)
    part_names = name_parts(table)
    table["part"] = table["river_id"].map(part_names)

    view = build_map(network, table, paths, part_names, cambodia_shape)
    view.save(str(OUTPUT / "hydro_cascades.html"))

    columns = ["system", "part", "plant", "country", "mw", "status", "status_source", "status_group",
               "basin", "river_name", "province", "latitude", "longitude", "upstream_area_km2",
               "outlet_latitude", "outlet_longitude"]
    table = table.sort_values(["system", "part", "upstream_area_km2"])
    table[columns].to_csv(OUTPUT / "hydro_cascades.csv", index=False)

    summary = (table.groupby(["system", "part"])
               .agg(plants=("plant", "count"), mw=("mw", "sum"),
                    cambodian=("country", lambda c: int((c == "Cambodia").sum())))
               .sort_values("mw", ascending=False))
    print(summary.to_string())
    print(f"\n{len(table)} plants in {table['part'].nunique()} parts and {table['system'].nunique()} systems")
    print(f"written {OUTPUT / 'hydro_cascades.html'}")


if __name__ == "__main__":
    main()
