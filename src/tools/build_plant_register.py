"""Every generator in Cambodia, standing, being built, planned or cancelled, in one table.

    python src/tools/build_plant_register.py

Writes fixed_data/plants/cambodia_generators.csv: one row per plant, with its technology, MW,
status, year, location and source. The scenarios are built from it (src/tools/build_scenarios.py).

Where the rows come from, in order of trust:

1. GEM, the Global Integrated Power Tracker of September 2026 (fixed_data/raw/plants/): every
   coal, oil and gas, hydro, solar, wind and bioenergy unit GEM lists for Cambodia, with its status
   and coordinates. Units of one plant with the same status are one row.
2. The WRI / Open Development Cambodia list (fixed_data/raw/hydro/): the hydro schemes GEM does not
   list (mostly small planned schemes), and small biomass, waste, coal and diesel plants. Its
   records date from 2020-2023; where GEM has the plant, GEM's row is used.
3. The PDP's Table 4 (fixed_data/adb_pdp_2022_2040/): the projects the plan adds. A project GEM or
   WRI already lists is matched to that row (columns pdp_project, pdp_mw, pdp_year). A project
   with no row of its own (generic solar, the biomass plant of each year, the CCGTs, the batteries,
   two dams) gets one, placed at the centre of its province.
4. IRENA's 2024 statistics: 878 MW of solar. GEM lists 516 MW; the difference is one row with no
   location.

Columns: plant, carrier, technology, status, mw, commissioning_year, latitude, longitude,
province, location (exact / province centre / none), pdp_project, pdp_mw, pdp_year, source, note.
"""

import re
import sys
import unicodedata
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "fixed_data" / "raw"
GEM_FILE = RAW / "plants" / "gipt_2026_09_cambodia.csv"
WRI_FILE = RAW / "hydro" / "wri_odc_cambodia_power_plants.csv"
PDP_TABLE4 = ROOT / "fixed_data" / "adb_pdp_2022_2040" / "table4_generation_plan_scenario4.csv"
PROVINCES = RAW / "boundaries" / "gadm41_KHM.gpkg"
OUTPUT = ROOT / "fixed_data" / "plants" / "cambodia_generators.csv"

GEM_SOURCE = "GEM Global Integrated Power Tracker, September 2026"
WRI_SOURCE = "WRI / Open Development Cambodia plant list (records 2020-2023)"
PDP_SOURCE = "ADB TA 52096-001 (Feb 2024), Cambodia PDP 2022-2040, Table 4"
IRENA_SOLAR_2024_MW = 878.0

# GEM's status words, kept as they are, plus WRI's mapped to them
WRI_STATUS = {
    "Operational": "operating",
    "Under Construction": "construction",
    "Planned": "planned",
    "Postponed": "postponed",
    "Unknown": "unknown",
}

# WRI names that are GEM plants under another name (the WRI row is then dropped)
WRI_TO_GEM = {
    "Lower Stung Russei Chrum": ["Russei Chrum Krom Lower", "Russei Chrum Krom Upper"],
    "Middle Stung Russei Chrum": ["Stung Russey Chrum Kandal"],
    "Stung Veal Thmor Kambot": ["Stung Veay Thmar Kambot"],
    "Stung Pursat I": ["Stung Pursat"],
    "Kamchay": ["Kamchay"],
    "Lower Sesan 2": ["Lower Sesan 2"],
    "Stung Atay": ["Stung Atay"],
    "Stung Tatay": ["Stung Tatay"],
    "Stung Tatai Leu": ["Stung Tatai Leu"],
    "Sambor": ["Sambor"],
    "Stung Treng": ["Stung Treng"],
}

# PDP Table 4 projects that are plants of the register under another name
PDP_TO_REGISTER = {
    "Han Seng Phase 1 & 2": "Han Seng power station",
    "Han Seng Phase 3": "Han Seng power station",
    "CIIDG 2 - Phase 1": "Sihanoukville CIIDG power station 2",
    "CIIDG 2 - Phase 2": "Sihanoukville CIIDG power station 2",
    "Royal Group Coal - Phase 1": "Botum Sakor power station (coal)",
    "Royal Group Coal - Phase 2": "Botum Sakor power station (coal)",
    "Stung Pursat 1": "Stung Pursat",
    "Upper Tatay": "Stung Tatai Leu",
    "Middle Stung Russei Chrum": "Stung Russey Chrum Kandal",
    "Stung Veal Thmor Kambot": "Stung Veay Thmar Kambot",
    "Lower Srepok 3A": "Lower Srepok III",
    "Lower Srepok 3B": "Lower Srepok III",
    "Lower Srepok 4": "Lower Srepok IV",
    "Prek Liang": "Prek Liang I",
    "Prek Liang - 2": "Prek Liang II",
    "Stung Meteuk 1": "Stung Meteuk I",
    "Stung Meteuk 2": "Stung Meteuk II",
    "Lower Sekong": "Lower Sekong",
    "Battambang 2": "Stung Battambang II",
    "Lower Sesan 3": "Lower Sesan III",
}

# PDP province names -> GADM 4.1 names
PROVINCE_ALIASES = {
    "battambang": "Batdâmbâng", "banteay meanchey": "Bântéay Méanchey", "koh kong": "Kaôh Kong",
    "sihanoukville": "Krong Preah Sihanouk", "preah sihanouk": "Krong Preah Sihanouk",
    "kratie": "Krâchéh", "kampong cham": "Kâmpóng Cham", "kampong chhnang": "Kâmpóng Chhnang",
    "kampong speu": "Kâmpóng Spœ", "kampong thom": "Kâmpóng Thum", "kampot": "Kâmpôt",
    "kandal": "Kândal", "mondulkiri": "Môndól Kiri", "oddar meanchey": "Otdar Mean Chey",
    "phnom penh": "Phnom Penh", "pursat": "Pouthisat", "preah vihear": "Preah Vihéar",
    "prey veng": "Prey Vêng", "ratanakiri": "Rôtânôkiri", "siem reap": "Siemréab",
    "stung treng": "Stœng Trêng", "svay rieng": "Svay Rieng", "takeo": "Takêv",
    "tbong khmum": "Tbong Khmum", "kep": "Kep", "pailin": "Krong Pailin",
}


# =====================================================================================================
# Helpers
# =====================================================================================================
def plain(text):
    """Lower case, no accents, single spaces: for comparing names."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def gem_carrier(row):
    kind = row["Type"]
    if kind == "coal":
        return "coal", "Coal"
    if kind == "hydropower":
        return "hydro", "Hydro"
    if kind == "utility-scale solar":
        return "solar", "Solar PV"
    if kind == "wind":
        return "onwind", "Onshore wind"
    if kind == "bioenergy":
        return "biomass", "Bioenergy"
    fuel = str(row["Fuel (combustion only)"])
    if "heavy fuel oil" in fuel:
        return "hfo", "Heavy fuel oil / LNG dual fuel"
    if "LNG" in fuel or "gas" in fuel:
        return "lng", "Gas (LNG)"
    return "oil", "Oil"


def wri_carrier(subtype):
    return {
        "Hydro": ("hydro", "Hydro"),
        "Coal": ("coal", "Coal"),
        "Oil": ("diesel", "Diesel / fuel oil"),
        "Solar": ("solar", "Solar PV"),
        "Wind": ("onwind", "Onshore wind"),
        "Biomass": ("biomass", "Bioenergy"),
        "Waste": ("biomass", "Waste / biogas"),
        "Mixed Fossil Fuel": ("hfo", "Heavy fuel oil / LNG dual fuel"),
    }[subtype]


class Provinces:
    """Province centres, for projects the PDP places only by province."""

    def __init__(self):
        shapes = gpd.read_file(PROVINCES, layer="ADM_ADM_1").to_crs(32648)    # UTM 48N, metres
        centres = shapes.geometry.representative_point().to_crs(4326)
        self.centre = {name: (point.y, point.x) for name, point in zip(shapes["NAME_1"], centres)}
        self.shapes = shapes.to_crs(4326)

    def gadm_name(self, province):
        key = plain(province)
        if key in PROVINCE_ALIASES:
            return PROVINCE_ALIASES[key]
        for name in self.centre:
            if plain(name) == key:
                return name
        return None

    def centre_of(self, province):
        name = self.gadm_name(province)
        return self.centre.get(name, (np.nan, np.nan))

    def province_at(self, latitude, longitude):
        if np.isnan(latitude) or np.isnan(longitude):
            return None
        from shapely.geometry import Point
        hit = self.shapes[self.shapes.contains(Point(longitude, latitude))]
        return hit["NAME_1"].iloc[0] if len(hit) else None


# =====================================================================================================
# The three sources
# =====================================================================================================
def wri_sites():
    """WRI / ODC coordinates by GEM plant name: used where GEM's own location is only approximate
    (GEM puts Sambor, Stung Treng and Stung Tatai Leu at the middle of the country)."""
    wri = pd.read_csv(WRI_FILE)
    sites = {}
    for _, plant in wri.iterrows():
        targets = WRI_TO_GEM.get(plant["project name"], [plant["project name"]])
        if len(targets) != 1:
            continue                       # one WRI site for two GEM plants: not precise enough
        sites[plain(targets[0])] = (float(plant["latitude"]), float(plant["longitude"]))
    return sites


def gem_rows():
    """GEM's Cambodian units, one row per plant and status."""
    sites = wri_sites()
    gem = pd.read_csv(GEM_FILE, low_memory=False)
    gem = gem[gem["Country/area"] == "Cambodia"].copy()
    gem["name"] = (gem["Plant / Project name"]
                   .str.replace(" hydroelectric plant", "", regex=False)
                   .str.replace("Phom Penh power sation", "Phnom Penh power station", regex=False))
    carriers = gem.apply(gem_carrier, axis=1)
    gem["carrier"] = [carrier for carrier, _ in carriers]
    gem["technology"] = [technology for _, technology in carriers]
    # Botum Sakor is two GEM plants under one name: the cancelled coal units and the LNG units
    is_botum_coal = (gem["name"] == "Botum Sakor power station") & (gem["carrier"] == "coal")
    gem.loc[is_botum_coal, "name"] = "Botum Sakor power station (coal)"
    is_botum_lng = (gem["name"] == "Botum Sakor power station") & (gem["carrier"] == "lng")
    gem.loc[is_botum_lng, "name"] = "Botum Sakor power station (LNG)"

    rows = []
    for (name, status, carrier), units in gem.groupby(["name", "Status", "carrier"], sort=False):
        first = units.iloc[0]
        unit_text = ", ".join(str(unit) for unit in units["Unit / Phase name"] if str(unit) not in ("--", "nan"))
        latitude, longitude = first["Latitude"], first["Longitude"]
        if pd.isna(latitude):
            location = "none"
        elif first["Location accuracy"] == "exact":
            location = "exact"
        elif plain(name) in sites:
            latitude, longitude = sites[plain(name)]
            location = "exact"
            unit_text = (unit_text + "; " if unit_text else "") + "site from the WRI / ODC list (GEM's is approximate)"
        else:
            location = "approximate"
        rows.append({
            "plant": name,
            "carrier": carrier,
            "technology": first["technology"],
            "status": status,
            "mw": units["Capacity (MW)"].sum(),
            "units": len(units),
            "commissioning_year": units["Start year"].max(),
            "latitude": latitude,
            "longitude": longitude,
            "province": first["Subnational unit (state, province)"],
            "location": location,
            "river": first["River / Watercourse (hydropower only)"],
            "owner": first["Owner(s)"],
            "source": GEM_SOURCE,
            "note": f"units: {unit_text}" if unit_text else "",
        })
    return pd.DataFrame(rows)


def wri_rows(register_names):
    """WRI / ODC plants GEM does not list."""
    wri = pd.read_csv(WRI_FILE)
    covered_by_gem = {plain(name) for name in register_names}
    rows = []
    for _, plant in wri.iterrows():
        name = plant["project name"]
        if name in WRI_TO_GEM:
            continue
        if plain(name) in covered_by_gem:
            continue
        subtype = plant["subtype"]
        status = WRI_STATUS.get(str(plant["current status"]).strip(), "unknown")
        # GEM's solar, wind and coal lists are fuller and newer; WRI adds only what is clearly missing.
        # Solar, wind and diesel rows GEM does not have are kept as "wri only": shown, never counted,
        # because most are GEM plants under another name, or retired.
        if subtype in ("Solar", "Wind"):
            note = f"WRI status: {status}. Not in GEM's list under this name (often the same plant " \
                   "under another name): kept for reference, not in the model."
            status = "wri only"
        elif subtype == "Coal" and name != "Suvannaphum Power Plant":
            continue
        elif subtype == "Mixed Fossil Fuel":
            continue                       # Koh Reah = GEM's Kandal / C7 dual-fuel plants
        elif subtype == "Oil":
            note = f"WRI status: {status}. Small diesel plant, not in GEM's list: probably retired or " \
                   "on standby; not in the model."
            status = "wri only"
        else:
            note = ""
        carrier, technology = wri_carrier(subtype)
        rows.append({
            "plant": name,
            "carrier": carrier,
            "technology": technology,
            "status": status,
            "mw": pd.to_numeric(plant["capacity (mw)"], errors="coerce"),
            "units": 1,
            "commissioning_year": pd.to_numeric(plant["year of completion"], errors="coerce"),
            "latitude": plant["latitude"],
            "longitude": plant["longitude"],
            "province": plant["province/state"],
            "location": "exact",
            "river": plant["tributary"],
            "owner": plant["sponsor/developer company"],
            "source": WRI_SOURCE,
            "note": note,
        })
    return pd.DataFrame(rows)


def pdp_projects():
    """Table 4, with a unique name for every row (the yearly biomass plants share one name)."""
    plan = pd.read_csv(PDP_TABLE4)
    names = []
    seen = {}
    for _, project in plan.iterrows():
        name = str(project["project"]).strip()
        if (plan["project"] == project["project"]).sum() > 1:
            name = f"{name} {int(project['year_online'])}"
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            name = f"{name} ({seen[name]})"
        names.append(name)
    plan["name"] = names
    return plan


PDP_CARRIER = {
    "Coal": ("coal", "Coal"), "Hydro": ("hydro", "Hydro"), "Solar PV": ("solar", "Solar PV"),
    "BESS": ("battery", "Battery storage"), "Biomass": ("biomass", "Bioenergy"),
    "CCGT/ICE": ("lng", "Gas (LNG) CCGT / ICE"),
}


def add_pdp(register, provinces):
    """Mark the register's plants that are PDP projects, and add the projects it has no row for."""
    register = register.copy()
    for column in ["pdp_project", "pdp_mw", "pdp_year"]:
        register[column] = None if column == "pdp_project" else np.nan

    plan = pdp_projects()
    new_rows = []
    for _, project in plan.iterrows():
        if project["technology"] in ("Laos Imports", "Thailand Imports"):
            continue                                         # imports are not generators
        target = PDP_TO_REGISTER.get(project["project"])
        if target is not None:
            match = register.index[register["plant"] == target]
            if len(match) == 0:
                raise RuntimeError(f"PDP project {project['project']}: no register row {target}")
            index = match[0]
            already = register.at[index, "pdp_project"]
            register.at[index, "pdp_project"] = (f"{already}; {project['name']}" if isinstance(already, str)
                                                 else project["name"])
            register.at[index, "pdp_mw"] = np.nansum([register.at[index, "pdp_mw"], project["capacity_mw"]])
            register.at[index, "pdp_year"] = np.nanmax([register.at[index, "pdp_year"], project["year_online"]])
            continue

        carrier, technology = PDP_CARRIER[project["technology"]]
        latitude, longitude = provinces.centre_of(project["province"])
        located = not np.isnan(latitude)
        new_rows.append({
            "plant": project["name"],
            "carrier": carrier,
            "technology": technology,
            "status": "pdp plan",
            "mw": project["capacity_mw"],
            "units": 1,
            "commissioning_year": project["year_online"],
            "latitude": latitude,
            "longitude": longitude,
            "province": project["province"],
            "location": "province centre" if located else "none",
            "river": None,
            "owner": None,
            "source": PDP_SOURCE,
            "note": "No plant list gives its site; placed at the centre of its province." if located
                    else "The PDP gives no province.",
            "pdp_project": project["name"],
            "pdp_mw": project["capacity_mw"],
            "pdp_year": project["year_online"],
        })
    return pd.concat([register, pd.DataFrame(new_rows)], ignore_index=True)


def irena_solar_row(register):
    gem_solar = register[(register["carrier"] == "solar") & (register["status"] == "operating")
                         & (register["source"] == GEM_SOURCE)]["mw"].sum()
    gap = round(IRENA_SOLAR_2024_MW - gem_solar, 1)
    return pd.DataFrame([{
        "plant": "Solar not in GEM's list (IRENA 2024 total less GEM)",
        "carrier": "solar", "technology": "Solar PV", "status": "operating", "mw": gap, "units": 1,
        "commissioning_year": np.nan, "latitude": np.nan, "longitude": np.nan, "province": None,
        "location": "none", "river": None, "owner": None,
        "source": "IRENA Renewable Energy Statistics 2025 (878 MW in 2024) less GEM's operating solar",
        "note": f"IRENA counts {IRENA_SOLAR_2024_MW:,.0f} MW of solar in 2024; GEM lists {gem_solar:,.0f} MW. "
                "The difference has no known site.",
        "pdp_project": None, "pdp_mw": np.nan, "pdp_year": np.nan,
    }])


# =====================================================================================================
def main():
    sys.stdout.reconfigure(encoding="utf-8")
    provinces = Provinces()

    gem = gem_rows()
    wri = wri_rows(gem["plant"])
    register = pd.concat([gem, wri], ignore_index=True)
    register = add_pdp(register, provinces)
    register = pd.concat([register, irena_solar_row(register)], ignore_index=True)

    # a province name for every located row, from the map (GEM's and WRI's spellings differ)
    for index, row in register.iterrows():
        found = provinces.province_at(float(row["latitude"]) if not pd.isna(row["latitude"]) else np.nan,
                                      float(row["longitude"]) if not pd.isna(row["longitude"]) else np.nan)
        if found:
            register.at[index, "province"] = found

    # a plant listed twice (its built units and a later phase) gets its status in the second name
    repeated = register["plant"].duplicated(keep=False) & (register["status"] != "operating")
    register.loc[repeated, "plant"] = register.loc[repeated, "plant"] + " (" + register.loc[repeated, "status"] + ")"
    if register["plant"].duplicated().any():
        raise RuntimeError(f"plant names repeat: {register[register['plant'].duplicated()]['plant'].tolist()}")

    register["mw"] = register["mw"].round(2)
    order = ["plant", "carrier", "technology", "status", "mw", "units", "commissioning_year", "latitude",
             "longitude", "province", "location", "river", "pdp_project", "pdp_mw", "pdp_year", "owner",
             "source", "note"]
    register = register[order].sort_values(["carrier", "status", "mw"], ascending=[True, True, False])
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    register.to_csv(OUTPUT, index=False)

    summary = register.pivot_table(index="carrier", columns="status", values="mw", aggfunc="sum",
                                   fill_value=0).round(0)
    print(summary.to_string())
    print(f"\n{len(register)} rows; written {OUTPUT}")


if __name__ == "__main__":
    main()
