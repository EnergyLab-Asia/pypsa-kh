"""The input maps of PyPSA-KH, in the house plot style (src/tools/plot_style.py).

    python src/tools/input_maps.py          (env pypsa_eskom: geopandas, rasterio, matplotlib)

Writes input_analysis/maps/:
    renewable_resources.png    solar PV output (Global Solar Atlas) and wind speed at 100 m (Global
                               Wind Atlas), over Cambodia
    installed_assets.png       every plant standing or being built, the PDP's new plants, and the
                               OpenStreetMap transmission grid
    regions.png                the provinces, the two weather regions the solar and wind profiles
                               stand for (west and east of the Mekong), the ERA5 cells, and the
                               model's one node with its import links
    hydro_rivers.png           every hydro plant on the GloFAS river network

Everything is read from fixed_data/ and scenario_data/baseline/.
"""

import ast
import math
import sys
from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from shapely.geometry import LineString

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plot_style as ps                          # noqa: E402
from glofas_rivers import MEKONG_KM2, RiverNetwork  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "fixed_data" / "raw"
OUTPUT = ROOT / "input_analysis" / "maps"

PROVINCES = RAW / "boundaries" / "gadm41_KHM.gpkg"
COUNTRIES = RAW / "boundaries" / "ne_50m_admin_0_countries.shp"
SOLAR = RAW / "solar" / "global_solar_atlas_cambodia" / \
    "Cambodia_GISdata_LTAy_AvgDailyTotals_GlobalSolarAtlas-v2_GEOTIFF" / "PVOUT.tif"
WIND = RAW / "wind" / "KHM_wind-speed_100m.tif"
GRID_LINES = RAW / "grid" / "KH_line.csv"
REGISTER = ROOT / "fixed_data" / "plants" / "cambodia_generators.csv"
WEATHER_CELLS = ROOT / "fixed_data" / "weather_cells.csv"
SCENARIO = ROOT / "scenario_data" / "baseline" / "inputs"

EXTENT = (102.2, 107.8, 10.2, 14.8)               # west, east, south, north
MEAN_LATITUDE = 12.5

# GADM names of the provinces east of the Mekong (they take the east solar and wind profiles)
EAST_PROVINCES = {"Stœng Trêng", "Rôtânôkiri", "Môndól Kiri", "Krâchéh", "Prey Vêng", "Svay Rieng", "Tbong Khmum"}

# the register's carriers on the map: (label, technology colour name, marker)
CARRIERS = {
    "coal": ("Coal", "Coal", "s"),
    "hfo": ("Oil / LNG dual fuel", "Oil", "D"),
    "lng": ("Gas (LNG)", "Gas", "h"),
    "biomass": ("Bioenergy", "Bioenergy", "P"),
    "hydro": ("Hydro", "Hydro", "o"),
    "solar": ("Solar PV", "Solar PV", "^"),
    "onwind": ("Wind", "Wind", "v"),
    "battery": ("Battery", "Battery", "X"),
}


# =====================================================================================================
# The base map
# =====================================================================================================
class BaseMap:
    def __init__(self):
        self.provinces = gpd.read_file(PROVINCES, layer="ADM_ADM_1").to_crs(4326)
        self.cambodia = self.provinces.dissolve()
        countries = gpd.read_file(COUNTRIES).to_crs(4326)
        self.neighbours = countries[countries["ADM0_A3"].isin(["THA", "LAO", "VNM"])]

    def axes(self, ax, province_lines=True):
        """Neighbours in grey, Cambodia's provinces, its border; the house map frame."""
        self.neighbours.plot(ax=ax, facecolor=ps.MAP["context_fill"], edgecolor="white", linewidth=0.5, zorder=0)
        if province_lines:
            self.provinces.boundary.plot(ax=ax, color="#BFBFBF", linewidth=0.4, zorder=2)
        self.cambodia.boundary.plot(ax=ax, color="black", linewidth=1.2, zorder=6)
        ax.set_xlim(EXTENT[0], EXTENT[1])
        ax.set_ylim(EXTENT[2], EXTENT[3])
        ax.set_aspect(1 / math.cos(math.radians(MEAN_LATITUDE)))
        ps.map_axes(ax)
        for name, (x, y) in {"THAILAND": (102.6, 14.55), "LAOS": (106.2, 14.65), "VIETNAM": (107.35, 11.6)}.items():
            ax.text(x, y, name, fontsize=9, color=ps.MAP["context_ink"], ha="center", va="center", zorder=7)
        scale_bar(ax)


def scale_bar(ax, km=100):
    """A 100 km bar in the lower left corner."""
    degrees = km / (111.32 * math.cos(math.radians(MEAN_LATITUDE)))
    x0, y0 = EXTENT[0] + 0.15, EXTENT[2] + 0.15
    ax.plot([x0, x0 + degrees], [y0, y0], color="black", linewidth=2, zorder=8)
    ax.text(x0 + degrees / 2, y0 + 0.07, f"{km} km", ha="center", va="bottom", fontsize=9, zorder=8)


def read_raster(path, cambodia, width=900):
    """A raster read at about `width` cells across, with everything outside Cambodia blank."""
    with rasterio.open(path) as source:
        scale = width / source.width
        shape = (max(1, int(source.height * scale)), width)
        values = source.read(1, out_shape=shape, resampling=Resampling.average).astype(float)
        transform = source.transform * source.transform.scale(source.width / shape[1], source.height / shape[0])
        bounds = source.bounds
    outside = geometry_mask(cambodia.geometry, out_shape=shape, transform=transform, invert=False)
    values[outside] = np.nan
    return values, (bounds.left, bounds.right, bounds.bottom, bounds.top)


def save(figure, name):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUTPUT / f"{name}.png")
    plt.close(figure)
    print(f"written {OUTPUT / (name + '.png')}", flush=True)


# =====================================================================================================
# 1. Renewable resources
# =====================================================================================================
def renewable_resources(base):
    figure, (solar_ax, wind_ax) = plt.subplots(1, 2, figsize=ps.FULL_SLIDE_TALL)

    solar, solar_extent = read_raster(SOLAR, base.cambodia)
    solar_annual = solar * 365                    # the atlas gives the daily average, kWh per kWp
    solar_map = LinearSegmentedColormap.from_list("solar", ["#FFFFFF", ps.technology_colour("Solar PV"),
                                                            ps.shade(ps.technology_colour("Solar PV"), 0.6)])
    base.axes(solar_ax)
    image = solar_ax.imshow(solar_annual, extent=solar_extent, cmap=solar_map, zorder=1,
                            vmin=np.nanpercentile(solar_annual, 1), vmax=np.nanpercentile(solar_annual, 99))
    figure.colorbar(image, ax=solar_ax, shrink=0.7, label="PV output (kWh per kWp a year)")
    solar_ax.set_title("Solar PV output, long-term average (Global Solar Atlas)")

    wind, wind_extent = read_raster(WIND, base.cambodia)
    wind_map = LinearSegmentedColormap.from_list("wind", ["#FFFFFF", ps.technology_colour("Wind"),
                                                          ps.shade(ps.technology_colour("Wind"), 0.55)])
    base.axes(wind_ax)
    image = wind_ax.imshow(wind, extent=wind_extent, cmap=wind_map, zorder=1,
                           vmin=np.nanpercentile(wind, 1), vmax=np.nanpercentile(wind, 99.5))
    figure.colorbar(image, ax=wind_ax, shrink=0.7, label="Mean wind speed at 100 m (m/s)")
    wind_ax.set_title("Wind speed at 100 m (Global Wind Atlas)")

    ps.frame(figure, "Cambodia's solar and wind resource",
             subtitle="Solar is strong and even across the country; wind is weak except on the eastern plateau "
                      "and the Cardamom hills",
             note="Sources: Global Solar Atlas 2.0 (World Bank / ESMAP, Solargis), PVOUT; Global Wind Atlas 3 (DTU, "
                  "World Bank / ESMAP), mean wind speed at 100 m. CC BY 4.0. The model's hourly profiles are ERA5 "
                  "2013 (fixed_data/renewable_profiles_2013.csv). Files: fixed_data/raw/solar, fixed_data/raw/wind.")
    save(figure, "renewable_resources")


# =====================================================================================================
# 2. Installed assets
# =====================================================================================================
def grid_lines():
    lines = pd.read_csv(GRID_LINES)
    rows = []
    for _, line in lines.iterrows():
        points = ast.literal_eval(line["lonlat"])
        voltages = [float(v) for v in str(line["tags.voltage"]).split(";") if v.replace(".", "").isdigit()]
        rows.append({"kv": max(voltages) / 1000 if voltages else np.nan, "geometry": LineString(points)})
    return gpd.GeoDataFrame(rows, crs=4326)


def voltage_style(kv):
    for minimum, label, colour, width in ps.VOLTAGE_CLASSES:
        if not np.isnan(kv) and kv >= minimum:
            return label, colour, width
    return ps.VOLTAGE_UNKNOWN[0], ps.VOLTAGE_UNKNOWN[1], ps.VOLTAGE_UNKNOWN[2]


def marker_area(mw):
    """Marker area in points squared, in proportion to MW."""
    return max(12.0, 0.55 * float(mw))


def label_largest(ax, plants, size_column, count):
    """Name the largest plants, one per site: a plant within ~15 km of one already named is skipped."""
    named = []
    for _, plant in plants.sort_values(size_column, ascending=False).iterrows():
        if len(named) == count:
            break
        here = (plant["longitude"], plant["latitude"])
        if any(math.hypot(here[0] - x, here[1] - y) < 0.25 for x, y in named):
            continue
        name = plant["plant"].replace(" power station", "").replace(" hydroelectric plant", "")
        ax.annotate(f"{name}  {plant[size_column]:,.0f} MW", here, xytext=(6, 4), textcoords="offset points",
                    fontsize=8, zorder=12,
                    bbox={"boxstyle": "round,pad=0.1", "facecolor": "white", "edgecolor": "none", "alpha": 0.7})
        named.append(here)


def installed_assets(base):
    register = pd.read_csv(REGISTER)
    figure, ax = plt.subplots(figsize=(9.0, 7.6))
    base.axes(ax)

    lines = grid_lines()
    used_classes = []
    for _, line in lines.iterrows():
        label, colour, width = voltage_style(line["kv"])
        xs, ys = line.geometry.xy
        ax.plot(xs, ys, color=colour, linewidth=width, zorder=3, solid_capstyle="round")
        if label not in used_classes:
            used_classes.append(label)

    standing = register[register["status"].isin(["operating", "construction"]) & register["latitude"].notna()]
    planned = register[(register["status"] == "pdp plan") & register["latitude"].notna()]
    planned_sites = register[register["pdp_project"].notna() & ~register["status"].isin(["operating", "construction"])
                             & ~register["status"].astype(str).str.startswith("cancelled")
                             & (register["location"] == "exact")]
    handles = []
    for carrier, (label, colour_name, marker) in CARRIERS.items():
        colour = ps.technology_colour(colour_name)
        here = standing[standing["carrier"] == carrier]
        if len(here):
            ax.scatter(here["longitude"], here["latitude"], s=[marker_area(mw) for mw in here["mw"]], marker=marker,
                       facecolor=colour, edgecolor="white", linewidth=0.6, zorder=10)
        future = pd.concat([planned[planned["carrier"] == carrier], planned_sites[planned_sites["carrier"] == carrier]])
        if len(future):
            ax.scatter(future["longitude"], future["latitude"],
                       s=[marker_area(mw if not pd.isna(mw) else 20) for mw in future["pdp_mw"].fillna(future["mw"])],
                       marker=marker, facecolor="none", edgecolor=colour, linewidth=1.1, zorder=9)
        if len(here) or len(future):
            handles.append(Line2D([], [], marker=marker, linestyle="", markerfacecolor=colour,
                                  markeredgecolor="white", markersize=8, label=label))
    handles.append(Line2D([], [], marker="o", linestyle="", markerfacecolor="none", markeredgecolor="black",
                          markersize=8, label="PDP plan (open marker)"))
    for label in used_classes:
        style = [s for s in ps.VOLTAGE_CLASSES if s[1] == label] or [ps.VOLTAGE_UNKNOWN]
        colour, width = (style[0][2], style[0][3]) if len(style[0]) == 4 else (style[0][1], style[0][2])
        handles.append(Line2D([], [], color=colour, linewidth=width + 0.5, label=label))

    label_largest(ax, standing, "mw", count=8)

    totals = standing.groupby("carrier")["mw"].sum()
    summary = ", ".join(f"{CARRIERS[c][0]} {totals[c]:,.0f}" for c in CARRIERS if c in totals)
    ps.frame(figure, "Cambodia's power plants and grid",
             subtitle=f"Standing or being built (filled), MW: {summary}",
             note="Plants: GEM Global Integrated Power Tracker (Sep 2026), WRI / Open Development Cambodia, PDP "
                  "2022-2040 Table 4 (projects without a known site sit at the centre of their province); marker "
                  "area is capacity. 362 MW of solar counted by IRENA has no known site and is not drawn. Grid: "
                  "OpenStreetMap via earth-osm. File: fixed_data/plants/cambodia_generators.csv.",
             legend=(handles, [handle.get_label() for handle in handles]), legend_cols=6)
    save(figure, "installed_assets")


# =====================================================================================================
# 3. Regions
# =====================================================================================================
def regions(base):
    figure, ax = plt.subplots(figsize=(9.0, 7.6))
    west_fill = ps.tint(ps.ACCENTS[0], 0.25)
    east_fill = ps.tint(ps.ACCENTS[5], 0.30)
    provinces = base.provinces.copy()
    provinces["side"] = np.where(provinces["NAME_1"].isin(EAST_PROVINCES), "east", "west")

    base.neighbours.plot(ax=ax, facecolor=ps.MAP["context_fill"], edgecolor="white", linewidth=0.5, zorder=0)
    provinces[provinces["side"] == "west"].plot(ax=ax, facecolor=west_fill, edgecolor="white", linewidth=0.8, zorder=1)
    provinces[provinces["side"] == "east"].plot(ax=ax, facecolor=east_fill, edgecolor="white", linewidth=0.8, zorder=1)
    base.axes(ax, province_lines=False)

    for _, province in provinces.iterrows():
        point = province.geometry.representative_point()
        ax.text(point.x, point.y, province["NAME_1"], fontsize=8, ha="center", va="center", zorder=8)

    cells = pd.read_csv(WEATHER_CELLS)
    for side, bus, colour in [("west", "KH_W", ps.ACCENTS[0]), ("east", "KH_E", ps.ACCENTS[5])]:
        here = cells[cells["bus"] == bus]
        ax.scatter(here["longitude"], here["latitude"], s=6, color=colour, zorder=7)

    # the one node and its import links
    node = (104.9, 12.5)
    ax.scatter([node[0]], [node[1]], s=160, marker="o", facecolor="white", edgecolor="black", linewidth=1.5, zorder=11)
    ax.text(node[0] + 0.12, node[1], "KH: one node", ha="left", va="center", fontsize=10, zorder=11,
            bbox={"boxstyle": "round,pad=0.15", "facecolor": "white", "edgecolor": "none"})
    links = pd.read_csv(SCENARIO / "interconnections.csv")
    regions_table = pd.read_csv(SCENARIO / "regions.csv").set_index("bus")
    for bus in ["LA", "TH"]:
        most = links[links["bus0"] == bus]["p_nom_mw"].max()
        start = (regions_table.at[bus, "longitude"], regions_table.at[bus, "latitude"])
        ax.annotate("", xy=node, xytext=start, zorder=10,
                    arrowprops={"arrowstyle": "-|>", "color": ps.REFERENCE, "linewidth": 1.5})
        ax.text(start[0], start[1] + 0.12, f"{regions_table.at[bus, 'label']}: up to {most:,.0f} MW",
                ha="center", va="bottom", fontsize=9, color=ps.REFERENCE, zorder=10)

    handles = [
        plt.Rectangle((0, 0), 1, 1, facecolor=west_fill, label="West of the Mekong: 'west' solar and wind profiles"),
        plt.Rectangle((0, 0), 1, 1, facecolor=east_fill, label="East of the Mekong: 'east' profiles"),
        Line2D([], [], marker="o", linestyle="", color=ps.ACCENTS[0], markersize=4, label="ERA5 cells (west)"),
        Line2D([], [], marker="o", linestyle="", color=ps.ACCENTS[5], markersize=4, label="ERA5 cells (east)"),
    ]
    ps.frame(figure, "Regions of the model",
             subtitle="Cambodia is one node with no limits inside it; the two weather regions only set which "
                      "solar and wind profile a plant follows",
             note="Provinces: GADM 4.1. The profiles are ERA5 2013 means over the windy or sunny cells of each region "
                  "(fixed_data/weather_cells.csv). Import limits: the PDP's contracted capacity in 2040 "
                  "(scenario_data/baseline/inputs/interconnections.csv).",
             legend=(handles, [handle.get_label() for handle in handles]), legend_cols=2)
    save(figure, "regions")


# =====================================================================================================
# 4. Hydro plants on the river network
# =====================================================================================================
HYDRO_STATUS = [
    ("operating", "Operating", "full"),
    ("construction", "Under construction", "half"),
    ("pdp", "In the PDP (2026-2040)", "ring"),
    ("other", "Other planned, announced or postponed", "small ring"),
]


def hydro_status(row):
    if row["status"] == "operating":
        return "operating"
    if row["status"] == "construction":
        return "construction"
    if isinstance(row["pdp_project"], str):
        return "pdp"
    return "other"


def hydro_rivers(base):
    network = RiverNetwork()
    figure, ax = plt.subplots(figsize=(9.0, 7.6))
    base.axes(ax)

    # rivers: width grows with upstream area; the Mekong main stem darkest
    segments, widths, colours = [], [], []
    for cell in network.cells_over(300):
        below = network.downstream(cell)
        if below is None:
            continue
        (lat0, lon0), (lat1, lon1) = network.position(cell), network.position(below)
        segments.append([(lon0, lat0), (lon1, lat1)])
        area = network.area_km2[cell]
        widths.append(0.4 + 0.45 * math.log10(area / 300 + 1) * 2)
        colours.append(ps.MAP["river"] if area >= MEKONG_KM2 else ps.tint(ps.MAP["river"], 0.55))
    ax.add_collection(LineCollection(segments, linewidths=widths, colors=colours, zorder=3, capstyle="round"))

    register = pd.read_csv(REGISTER)
    hydro = register[(register["carrier"] == "hydro") & register["latitude"].notna()
                     & ~register["status"].astype(str).str.startswith("cancelled")].copy()
    hydro["group"] = hydro.apply(hydro_status, axis=1)
    colour = ps.technology_colour("Hydro")
    for group, label, look in HYDRO_STATUS:
        here = hydro[hydro["group"] == group]
        mw = here["pdp_mw"].fillna(here["mw"]).fillna(5)
        sizes = [marker_area(value) for value in mw]
        if look == "full":
            ax.scatter(here["longitude"], here["latitude"], s=sizes, facecolor=colour, edgecolor="white",
                       linewidth=0.6, zorder=10, label=label)
        elif look == "half":
            ax.scatter(here["longitude"], here["latitude"], s=sizes, facecolor=ps.tint(colour, 0.5), edgecolor=colour,
                       linewidth=1.0, zorder=10, label=label)
        elif look == "ring":
            ax.scatter(here["longitude"], here["latitude"], s=sizes, facecolor="none", edgecolor=colour,
                       linewidth=1.3, zorder=9, label=label)
        else:
            ax.scatter(here["longitude"], here["latitude"], s=sizes, facecolor="none", edgecolor=ps.OTHER,
                       linewidth=0.7, zorder=8, label=label)

    label_largest(ax, hydro.assign(size=hydro["pdp_mw"].fillna(hydro["mw"])), "size", count=9)

    # legend markers at one size (the plot's own handles take the first plant's size)
    handles = [
        Line2D([], [], marker="o", linestyle="", markersize=9, markerfacecolor=colour, markeredgecolor="white"),
        Line2D([], [], marker="o", linestyle="", markersize=9, markerfacecolor=ps.tint(colour, 0.5),
               markeredgecolor=colour),
        Line2D([], [], marker="o", linestyle="", markersize=9, markerfacecolor="none", markeredgecolor=colour),
        Line2D([], [], marker="o", linestyle="", markersize=6, markerfacecolor="none", markeredgecolor=ps.OTHER),
    ]
    labels = [label for _, label, _ in HYDRO_STATUS]
    handles.append(Line2D([], [], color=ps.MAP["river"], linewidth=2.5))
    labels.append("Mekong main stem")
    handles.append(Line2D([], [], color=ps.tint(ps.MAP["river"], 0.55), linewidth=1.5))
    labels.append("Rivers (GloFAS, over 300 km² upstream)")
    ps.frame(figure, "Hydro plants on Cambodia's rivers",
             subtitle="The large schemes are on the 3S rivers (Sesan, Srepok, Sekong) in the north-east and on the "
                      "Cardamom rivers in the south-west",
             note="Plants: GEM (Sep 2026) and WRI / Open Development Cambodia; marker area is capacity (the PDP's MW "
                  "where the PDP has the plant). Rivers: GloFAS v4 drain directions and upstream area, 0.05 degree. "
                  "The cascades are traced in input_analysis/hydro_cascades.html; each plant's basin in "
                  "input_analysis/hydro_basins.html.",
             legend=(handles, labels), legend_cols=3)
    save(figure, "hydro_rivers")


# =====================================================================================================
def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ps.apply()
    base = BaseMap()
    renewable_resources(base)
    installed_assets(base)
    regions(base)
    hydro_rivers(base)


if __name__ == "__main__":
    main()
