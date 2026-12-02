"""Build the PyPSA-KH scenarios: every Cambodian generator, the PDP's plan, GloFAS hydro, 2013 weather.

    python src/tools/build_scenarios.py            (refuses to overwrite: give --force)

Writes
    scenario_data/baseline/          the model chooses what is built from 2026 on (solar, wind,
                                     batteries, gas); what stands, what is being built, and what the
                                     PDP has committed or contracted is fixed (coal, hydro, biomass,
                                     imports)
    scenario_data/pdp_scenario4/     the PDP's Scenario 4: every plant of Table 4 at its year, on top
                                     of the plants standing, and nothing else may be built
    scenario_data/pypsa_kh_inputs.xlsx   the baseline as an Excel workbook
Each scenario folder also gets sources/: the tables it was made from, which the report carries.

Cambodia is ONE node (KH), with no internal grid limits. Laos and Thailand are the neighbours it
imports from; each import phase of the PDP is one one-way link from its year.

Run first (each writes into fixed_data/):
    src/tools/build_plant_register.py   every generator: GEM (Sep 2026), WRI / ODC, PDP Table 4
    src/tools/glofas_hydro.py           each hydro plant's 2013 energy and monthly pattern (GloFAS)
    src/tools/extract_fixed_data.py     PyPSA-Earth's demand profile for Cambodia (GEGIS, 2013)

Where the numbers come from
---------------------------
    fixed_data/plants/cambodia_generators.csv    every plant, its MW, status, year and site
    fixed_data/hydro/glofas_hydro_2013.csv       hydro energy: each plant's GloFAS river flow in
                                                 2013 against a design flow (exceeded 30% of days)
    fixed_data/raw/demand/                       PyPSA-Earth's hourly demand shape (GEGIS SSP2-2.6,
                                                 weather year 2013), scaled to the PDP's energy and
                                                 peak of each year (the user's choice, 2 Dec 2026)
    fixed_data/adb_pdp_2022_2040/                the PDP: demand levels, Table 4 projects and
                                                 imports, investment costs of solar and gas
    fixed_data/renewable_profiles_2013.csv       solar and wind, ERA5 2013, west and east of the Mekong
    fixed_data/reference/                        renewable potentials, fuel prices and thermal costs
                                                 (CCG Starter Kit), wind and battery costs (PyPSA
                                                 technology-data), CO2 factors of imports

Only the 2013 weather year is used: river flow, sunshine, wind and the demand shape are all 2013.
Assumptions are listed in the issues table, which the report shows.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from pypsa_kh import inputs as input_tools      # noqa: E402
from pypsa_kh import settings, workbook         # noqa: E402

FIXED = ROOT / "fixed_data"
ADB = FIXED / "adb_pdp_2022_2040"
REFERENCE = FIXED / "reference"
PROFILES = FIXED / "renewable_profiles_2013.csv"
REGISTER = FIXED / "plants" / "cambodia_generators.csv"
GLOFAS_HYDRO = FIXED / "hydro" / "glofas_hydro_2013.csv"
DEMAND_PROFILE = FIXED / "raw" / "demand" / "gegis_ssp2-2.6_cambodia_era5_2013.csv"
SCENARIOS = ROOT / "scenario_data"
WORKBOOK = SCENARIOS / "pypsa_kh_inputs.xlsx"

ADB_SOURCE = "ADB TA 52096-001 (Feb 2024), Cambodia PDP 2022-2040"
GEM_SOURCE = "GEM Global Integrated Power Tracker, September 2026"
PLAN_YEARS = [2030, 2035, 2040]
BASE_YEAR = 2025                        # projects of the PDP up to this year count as built
DEMAND_SHAPE_YEAR = 2030                # PyPSA-Earth's (GEGIS) profile of this prediction year
UTC_OFFSET_HOURS = 7                    # GEGIS hours are UTC; Cambodia is UTC+7
BUS = "KH"

# ---- assumptions (each is repeated in the issues table) ---------------------------------------------
RESERVOIR_FROM_MW = 100                 # a hydro plant of at least this size has a reservoir
IMPORT_PRICE = 60.0                     # USD/MWh for every neighbour: no contract price is published
PDP_BATTERY_HOURS = 2                   # the PDP's batteries: Figure 5 implies about 770 USD/kW
LINK_PRICE = 0.1                        # USD/MWh on every link: stops power going round in circles

# Provinces east of the Mekong take the east weather profiles (GADM 4.1 names, as in the register,
# and the PDP's English names)
EAST_PROVINCES = {"Stœng Trêng", "Rôtânôkiri", "Môndól Kiri", "Krâchéh", "Prey Vêng", "Svay Rieng",
                  "Tbong Khmum", "Stung Treng", "Ratanakiri", "Mondulkiri", "Kratie", "Prey Veng"}

# Thermal carriers the register uses and the model's default_costs know
THERMAL_CARRIERS = ["coal", "hfo", "lng", "biomass"]


# =================================================================================================
# Reading the sources
# =================================================================================================
def adb(name: str) -> pd.DataFrame:
    return pd.read_csv(ADB / f"{name}.csv")


def reference(name: str) -> pd.DataFrame:
    return pd.read_csv(REFERENCE / f"{name}.csv")


def side_of(province: str) -> str:
    """'east' or 'west' of the Mekong; a project without a site ('To be determined') counts as west."""
    return "east" if province in EAST_PROVINCES else "west"


def plant_name(row: pd.Series, seen: dict) -> str:
    """The project name of Table 4, made unique: the PDP lists "Biomass Plant" once a year."""
    name = str(row["project"])
    if name == "Biomass Plant":
        name = f"Biomass Plant {int(row['year_online'])}"
    seen[name] = seen.get(name, 0) + 1
    return name if seen[name] == 1 else f"{name} ({seen[name]})"


def table4() -> pd.DataFrame:
    """Table 4 with a unique plant name, a status and the side of the Mekong."""
    plan = adb("table4_generation_plan_scenario4")
    seen = {}
    plan["plant"] = [plant_name(row, seen) for _, row in plan.iterrows()]
    plan["status"] = np.where(plan["year_online"] <= BASE_YEAR, "operating", "planned")
    plan["side"] = plan["province"].map(side_of)
    return plan


def fleet_before_2022() -> dict:
    fleet = adb("fleet_before_2022")
    return dict(zip(fleet["technology"], fleet["capacity_mw"]))


def register() -> pd.DataFrame:
    """Every generator (build_plant_register.py)."""
    if not REGISTER.exists():
        raise SystemExit(f"{REGISTER} is missing: run src/tools/build_plant_register.py first.")
    return pd.read_csv(REGISTER)


def glofas_hydro() -> pd.DataFrame:
    """Each hydro plant's GloFAS 2013 energy per MW and monthly shares (glofas_hydro.py)."""
    if not GLOFAS_HYDRO.exists():
        raise SystemExit(f"{GLOFAS_HYDRO} is missing: run src/tools/glofas_hydro.py first.")
    return pd.read_csv(GLOFAS_HYDRO).set_index("plant")


def pdp_names(text) -> list[str]:
    """The PDP project names a register row stands for ("A; B" when two projects share a plant)."""
    return [name.strip() for name in str(text).split(";")] if isinstance(text, str) else []


def side_of_plant(row: pd.Series) -> str:
    """'east' or 'west' of the Mekong, from the plant's province (no province: west)."""
    return "east" if str(row.get("province")) in EAST_PROVINCES else "west"


def coordinates(row: pd.Series) -> tuple[float, float]:
    return float(row["latitude"]), float(row["longitude"])


def implied_cost(technology: str) -> float:
    """USD/kW implied by Figure 5 for what the PDP plans in 2026-2040."""
    costs = adb("implied_unit_costs")
    row = costs[(costs["technology"] == technology) & (costs["period"] == "planned 2026-40")].iloc[0]
    return float(row["implied_usd_per_kw"])


# =================================================================================================
# The tables
# =================================================================================================
def regions_table() -> pd.DataFrame:
    return pd.DataFrame([
        {"bus": BUS, "domestic": True, "country": "KH", "label": "Cambodia", "longitude": 104.9, "latitude": 12.5,
         "note": "The whole country as one node: no limits inside Cambodia."},
        {"bus": "LA", "domestic": False, "country": "LA", "label": "Laos", "longitude": 105.95, "latitude": 14.45,
         "note": "Imports under the PDP's Lao power purchase agreements."},
        {"bus": "TH", "domestic": False, "country": "TH", "label": "Thailand", "longitude": 102.1, "latitude": 13.85,
         "note": "Imports over the 500 kV line from Thailand (PDP phases 1 to 8)."},
    ])


def pypsa_earth_profile() -> pd.Series:
    """PyPSA-Earth's hourly demand for Cambodia (GEGIS SSP2-2.6, weather year 2013), in local time.

    GEGIS hours are UTC; moved 7 hours on, hour 0 is midnight in Phnom Penh. The last 7 hours of
    the year wrap round to the start, so the year keeps 8,760 hours.
    """
    if not DEMAND_PROFILE.exists():
        raise SystemExit(f"{DEMAND_PROFILE} is missing: run src/tools/extract_fixed_data.py first.")
    profile = pd.read_csv(DEMAND_PROFILE)[f"mw_{DEMAND_SHAPE_YEAR}"].to_numpy()
    return pd.Series(np.roll(profile, UTC_OFFSET_HOURS))


def demand_tables() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """PyPSA-Earth's hourly shape, the demands row, and the PDP's energy and peak by year.

    The level is the PDP's (medium growth with energy efficiency), not PyPSA-Earth's: PyPSA-Earth
    has Cambodia at 9.2 TWh in 2030, a third of the PDP's 30.1 TWh and below 2022's actual
    16.2 TWh. The user chose PyPSA-Earth's shape at the PDP's level (2 December 2026).
    """
    profile = pypsa_earth_profile()
    curve_name = f"PyPSA-Earth {DEMAND_SHAPE_YEAR} shape"
    demand_curves = pd.DataFrame({"hour": range(8760), curve_name: profile.round(2)})

    energy = adb("table2_energy_demand_gwh").set_index("year")["medium_with_ee_gwh"]
    peak = adb("table3_peak_demand_mw").set_index("year")["medium_with_ee_mw"]

    # the growth rates are kept for any year without a target: the PDP's average 2030-2040
    years = 2040 - DEMAND_SHAPE_YEAR
    energy_rate = ((energy[2040] / energy[DEMAND_SHAPE_YEAR]) ** (1 / years) - 1) * 100
    peak_rate = ((peak[2040] / peak[DEMAND_SHAPE_YEAR]) ** (1 / years) - 1) * 100
    stock_twh = profile.sum() / 1e6
    demands = pd.DataFrame([{
        "name": "Cambodia", "active": True, "bus": BUS, "curve": curve_name, "base_year": DEMAND_SHAPE_YEAR,
        "energy_growth_pct": round(energy_rate, 2), "peak_growth_pct": round(peak_rate, 2),
        "min_growth_pct": round(peak_rate, 2),
        "note": (f"Shape: PyPSA-Earth's demand for Cambodia (GEGIS SSP2-RCP2.6, prediction year "
                 f"{DEMAND_SHAPE_YEAR}, weather year 2013, moved from UTC to local time). Level: the PDP's, not "
                 f"PyPSA-Earth's ({stock_twh:.1f} TWh in {DEMAND_SHAPE_YEAR}): each year's energy and peak are in "
                 f"demand_targets ({ADB_SOURCE}, Tables 2-3, medium growth with energy efficiency). The rates "
                 "are the PDP's average 2030-2040, used only for a year that has no target."),
    }])

    targets = pd.DataFrame({
        "name": "Cambodia",
        "year": energy.index,
        "energy_gwh": energy.values,
        "peak_mw": peak.reindex(energy.index).values,
        "min_mw": np.nan,
        "note": f"{ADB_SOURCE}, Table 2 (GWh) and Table 3 (MW): Med/Base with EE.",
    })
    targets = targets[targets["year"] >= BASE_YEAR].reset_index(drop=True)
    return demand_curves, demands, targets


HYDRO_METHOD = ("annual_gwh and monthly_profile: GloFAS v4 river flow at the plant in 2013 against a design "
                "flow exceeded on 30% of the days; full output at the design flow or more, in proportion below "
                "(src/tools/glofas_hydro.py). kind: ASSUMPTION, 100 MW or more has a reservoir.")


def hydro_table(plan: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Every Cambodian hydro plant, with its GloFAS 2013 energy, and the monthly shares table.

    In the model (active): the plants standing or being built (GEM, WRI / ODC), and the PDP's new
    dams at their year, placed at the site of the plant they are matched to. Listed only (not
    active): the other planned, announced and postponed schemes, so the report shows them.
    """
    plants = register()
    hydro = plants[plants["carrier"] == "hydro"].set_index("plant")
    flows = glofas_hydro()
    monthly = {"month": list(range(1, 13))}
    rows = []

    def energy_of(site_name, province):
        """(MWh per MW in 2013, monthly profile column, how the energy was found)."""
        if site_name in flows.index:
            if site_name not in monthly:
                monthly[site_name] = [flows.at[site_name, f"share_{month:02d}"] for month in range(1, 13)]
            return flows.at[site_name, "mwh_per_mw_2013"], site_name, HYDRO_METHOD
        # no site of its own: the average of the plants in its province with a GloFAS row
        mates = [name for name in flows.index
                 if str(hydro.at[name, "province"]) == str(province)] if province else []
        if not mates:
            mates = list(flows.index)
        column = f"average of {province or 'all plants'}"
        if column not in monthly:
            monthly[column] = [float(flows.loc[mates, f"share_{month:02d}"].mean()) for month in range(1, 13)]
        note = (f"ASSUMPTION: the plant has no known site, so it takes the average GloFAS 2013 energy and "
                f"monthly pattern of the {len(mates)} plants with a site in {province or 'Cambodia'}.")
        return float(flows.loc[mates, "mwh_per_mw_2013"].mean()), column, note

    def add(name, status, active, mw, year, site_name, site_row, source, extra_note=""):
        mwh_per_mw, profile, note = energy_of(site_name, site_row.get("province"))
        rows.append({
            "plant": name, "active": active, "status": status, "bus": BUS,
            "latitude": site_row["latitude"], "longitude": site_row["longitude"], "p_nom_mw": mw,
            "commissioning_year": year, "decommissioning_year": np.nan,
            "annual_gwh": round(mw * mwh_per_mw / 1000, 1),
            "kind": "reservoir" if mw >= RESERVOIR_FROM_MW else "run_of_river",
            "monthly_profile": profile, "note": (extra_note + " " + note).strip(), "source": source,
        })

    # 1. standing or being built
    built = hydro[hydro["status"].isin(["operating", "construction"])]
    for name, plant in built.iterrows():
        year = np.nan if plant["status"] == "operating" else plant["commissioning_year"]
        source = plant["source"] + (f"; PDP: {plant['pdp_project']}" if isinstance(plant["pdp_project"], str) else "")
        add(name, plant["status"], True, plant["mw"], year, name, plant, source)

    # 2. the PDP's new dams, each at the site of the plant it is matched to
    for _, project in plan[plan["technology"] == "Hydro"].iterrows():
        matched = hydro[hydro["pdp_project"].map(lambda text: project["plant"] in pdp_names(text))]
        if len(matched) and matched.iloc[0]["status"] in ("operating", "construction"):
            continue                                       # already in as a plant being built
        if len(matched):
            site_name = matched.index[0]
            site_row = matched.iloc[0]
            site_note = f"Site: {site_name} ({site_row['source']})."
        else:
            site_name = project["plant"]
            site_row = hydro.loc[project["plant"]] if project["plant"] in hydro.index else {
                "latitude": np.nan, "longitude": np.nan, "province": project["province"]}
            site_note = "No plant list gives its site."
        add(project["plant"], "pdp plan", True, project["capacity_mw"], project["year_online"],
            site_name, site_row, f"{ADB_SOURCE}, Table 4 ({project['province']}).", site_note)

    # 3. everything else, listed only
    in_model = {row["plant"] for row in rows}
    matched_sites = set(hydro[hydro["pdp_project"].notna()].index)
    others = hydro[~hydro.index.isin(in_model) & ~hydro.index.isin(matched_sites)
                   & ~hydro["status"].astype(str).str.startswith("cancelled")
                   & (hydro["location"] == "exact")]
    for name, plant in others.iterrows():
        if pd.isna(plant["mw"]) or name not in flows.index:
            continue
        add(name, str(plant["status"]), False, plant["mw"], np.nan, name, plant, plant["source"],
            "Listed only: not in the PDP's plan, so not in the model.")

    columns = ["plant", "active", "status", "bus", "latitude", "longitude", "p_nom_mw", "commissioning_year",
               "decommissioning_year", "annual_gwh", "kind", "monthly_profile", "note", "source"]
    return pd.DataFrame(rows)[columns], pd.DataFrame(monthly).round(5)


def dispatchable_table(plan: pd.DataFrame, pdp_fixed: bool) -> pd.DataFrame:
    """Coal, oil, gas and biomass, plant by plant: GEM's list, the PDP's projects, the gas candidate."""
    rows = []

    def add(plant, carrier, status, mw, year, note, source, active=True, extendable=False, overnight=np.nan,
            latitude=np.nan, longitude=np.nan):
        rows.append({
            "plant": plant, "active": active, "carrier": carrier, "status": status, "bus": BUS,
            "latitude": latitude, "longitude": longitude, "p_nom_mw": mw, "extendable": extendable,
            "p_nom_min_mw": np.nan, "p_nom_max_mw": np.nan, "commissioning_year": year,
            "decommissioning_year": np.nan, "efficiency": np.nan, "tco2_per_mwh_th": np.nan,
            "availability": np.nan, "min_stable_share": np.nan, "annual_limit_gwh": np.nan,
            "fuel_usd_per_mwh_th": np.nan, "vom_usd_per_mwh": np.nan, "fom_pct_per_year": np.nan,
            "overnight_usd_per_kw": overnight, "lifetime_years": np.nan, "note": note, "source": source,
        })

    plants = register()
    thermal = plants[plants["carrier"].isin(THERMAL_CARRIERS)]

    # 1. standing or being built (GEM, and the few WRI / ODC plants GEM lacks)
    for _, plant in thermal[thermal["status"].isin(["operating", "construction"])].iterrows():
        year = np.nan if plant["status"] == "operating" else plant["commissioning_year"]
        note = str(plant["note"]) if isinstance(plant["note"], str) else ""
        if plant["carrier"] == "hfo":
            note += " Dual fuel (heavy fuel oil and LNG); costed on heavy fuel oil."
        if isinstance(plant["pdp_project"], str):
            note += f" PDP: {plant['pdp_project']}."
        add(plant["plant"], plant["carrier"], plant["status"], plant["mw"], year, note.strip(), plant["source"],
            latitude=plant["latitude"], longitude=plant["longitude"])

    # 2. the PDP coal GEM lists as cancelled (Royal Group = Botum Sakor coal), kept as a reminder
    for _, plant in thermal[thermal["status"].astype(str).str.startswith("cancelled")
                            & thermal["pdp_project"].notna()].iterrows():
        add(plant["plant"], plant["carrier"], plant["status"], plant["pdp_mw"], plant["pdp_year"],
            f"Switched off: the PDP has it ({plant['pdp_project']}), but GEM lists it as cancelled; the site is "
            "being built as an LNG plant instead.", plant["source"], active=False,
            latitude=plant["latitude"], longitude=plant["longitude"])

    # 3. the PDP's projects with no plant of their own: the biomass plant of each year, the CCGTs
    for _, plant in thermal[thermal["status"] == "pdp plan"].iterrows():
        is_gas = plant["carrier"] == "lng"
        note = f"Placed at the centre of {plant['province']}."
        if is_gas:
            note += (" The PDP leaves the technology open (CCGT or engines); costed as a CCGT on LNG."
                     + ("" if pdp_fixed else " Switched off: in this scenario the model decides on gas."))
        add(plant["plant"], plant["carrier"], "planned", plant["mw"], plant["commissioning_year"], note,
            plant["source"], active=(pdp_fixed or not is_gas),
            latitude=plant["latitude"], longitude=plant["longitude"])

    # 4. planned plants outside the PDP, listed only
    for _, plant in thermal[thermal["status"].isin(["pre-construction", "announced", "planned"])].iterrows():
        add(plant["plant"], plant["carrier"], plant["status"], plant["mw"], plant["commissioning_year"],
            "Listed only: not in the PDP's plan, so not in the model.", plant["source"], active=False,
            latitude=plant["latitude"], longitude=plant["longitude"])

    gas_cost = implied_cost("CCGT/ICE")
    add("New gas (CCGT/ICE)", "lng", "candidate", 0.0, 2030,
        f"The model may build gas from 2030. Overnight cost: {gas_cost:,.0f} USD/kW, the PDP's gas investment "
        "(Figure 5, 676 MUSD) over the 900 MW it plans." + ("" if not pdp_fixed else " Switched off: PDP plan only."),
        f"{ADB_SOURCE}, Figure 5.", active=not pdp_fixed, extendable=True, overnight=gas_cost)
    add("New coal", "coal", "candidate", 0.0, 2030,
        "Switched off: the PDP builds no coal beyond the plants committed by 2024.",
        "PDP policy (ADB report, page 2).", active=False, extendable=True)
    return pd.DataFrame(rows)


def renewable_table(pdp_fixed: bool) -> pd.DataFrame:
    """Solar and wind plant by plant: GEM's operating solar (and IRENA's remainder), the PDP's new
    solar from 2026, and the planned plants outside the PDP (listed only)."""
    plants = register()
    renewables = plants[plants["carrier"].isin(["solar", "onwind"])]
    rows = []

    def add(plant, active, status, year, note):
        rows.append({
            "plant": plant["plant"], "active": active, "carrier": plant["carrier"], "status": status, "bus": BUS,
            "latitude": plant["latitude"], "longitude": plant["longitude"], "p_nom_mw": plant["mw"],
            "commissioning_year": year, "decommissioning_year": np.nan,
            "profile": f"{plant['carrier']} {side_of_plant(plant)}", "note": note.strip(), "source": plant["source"],
        })

    for _, plant in renewables[renewables["status"] == "operating"].iterrows():
        note = str(plant["note"]) if isinstance(plant["note"], str) else ""
        add(plant, True, "operating", np.nan, note)

    for _, plant in renewables[renewables["status"] == "pdp plan"].iterrows():
        year = plant["commissioning_year"]
        if year <= BASE_YEAR:
            continue           # built by 2025: GEM's operating solar and IRENA's remainder hold it
        note = f"Placed at the centre of {plant['province']}."
        if not pdp_fixed:
            note += " Switched off: in this scenario the model decides on solar from 2026."
        add(plant, pdp_fixed, "planned", year, note)

    for _, plant in renewables[renewables["status"].isin(["pre-construction", "announced", "construction"])].iterrows():
        add(plant, False, plant["status"], plant["commissioning_year"],
            "Listed only: not in the PDP's plan, so not in the model.")
    return pd.DataFrame(rows)


def storage_table(pdp_fixed: bool) -> pd.DataFrame:
    """The PDP's batteries (no other list has any)."""
    plants = register()
    rows = []
    for _, plant in plants[plants["carrier"] == "battery"].iterrows():
        committed = plant["commissioning_year"] <= BASE_YEAR
        note = (f"storage_hours: ASSUMPTION, {PDP_BATTERY_HOURS} h; the PDP gives MW only, and its battery "
                "investment (Figure 5) is about 770 USD per kW, which buys about 2 hours at today's prices.")
        if not committed and not pdp_fixed:
            note += " Switched off: in this scenario the model decides on batteries from 2026."
        rows.append({
            "plant": plant["plant"], "active": bool(committed or pdp_fixed), "carrier": "battery",
            "status": "operating" if committed else "planned", "bus": BUS,
            "latitude": plant["latitude"], "longitude": plant["longitude"],
            "p_nom_mw": plant["mw"], "storage_hours": PDP_BATTERY_HOURS, "round_trip_efficiency": np.nan,
            "commissioning_year": plant["commissioning_year"], "decommissioning_year": np.nan,
            "note": note, "source": plant["source"],
        })
    return pd.DataFrame(rows)


def candidates_table(pdp_fixed: bool) -> pd.DataFrame:
    """Solar and wind with the west and the east weather profile, and batteries, all at the one node."""
    old = reference("candidates").set_index("candidate")
    rows = []
    for side, old_bus in [("west", "KH_W"), ("east", "KH_E")]:
        for carrier in ["solar", "onwind"]:
            rows.append({
                "candidate": f"{carrier} {side}", "active": not pdp_fixed, "bus": BUS, "carrier": carrier,
                "profile": f"{carrier} {side}", "p_nom_min_mw": 0.0,
                "p_nom_max_mw": old.loc[f"{old_bus} {carrier}", "p_nom_max_mw"],
                "note": f"{side.capitalize()} of the Mekong. " + str(old.loc[f"{old_bus} {carrier}", "note"]),
            })
    rows.append({"candidate": "battery", "active": not pdp_fixed, "bus": BUS, "carrier": "battery", "profile": "",
                 "p_nom_min_mw": 0.0, "p_nom_max_mw": np.nan,
                 "note": "Lithium-ion; hours of storage: the setting costs.battery_hours."})
    return pd.DataFrame(rows)


def interconnections_table(plan: pd.DataFrame, fleet: dict) -> pd.DataFrame:
    """The import capacity from each neighbour, one row for each step the PDP's phases make.

    Each row is a one-way link into Cambodia carrying the neighbour's whole contracted MW in the
    years from_year to to_year; the next row takes over when the next phase comes in. So in any year
    exactly one link per neighbour is in service. The phases themselves are in Table 4 (sources/).
    """
    neighbours = {"LA": ("Laos", "Laos Imports", fleet["Laos Imports"]),
                  "TH": ("Thailand", "Thailand Imports", fleet["Thailand Imports"])}
    rows = []
    for bus, (country, technology, standing) in neighbours.items():
        phases = plan[plan["technology"] == technology]
        added_by_year = phases.groupby("year_online")["capacity_mw"].sum()

        # (first year, MW) of every step; the step before the first phase is the capacity before 2022
        steps = []
        if standing > 0:
            steps.append((np.nan, standing))
        total = standing
        for year, added in added_by_year.items():
            total += added
            steps.append((int(year), total))

        for position, (first_year, mw) in enumerate(steps):
            last_year = steps[position + 1][0] - 1 if position + 1 < len(steps) else np.nan
            in_year = phases[phases["year_online"] == first_year]["plant"].tolist()
            note = (f"Contracted import capacity: {', '.join(in_year)} added in {first_year}." if in_year
                    else f"Imports standing before 2022 ({ADB_SOURCE}, Figure 4: 445 MW in 2022).")
            label = "before 2022" if pd.isna(first_year) else f"from {first_year}"
            rows.append({
                "link": f"{bus}->{BUS} {label}", "connection": f"{country} imports {label}", "active": True,
                "bus0": bus, "bus1": BUS, "p_nom_mw": mw, "marginal_cost_usd_per_mwh": LINK_PRICE,
                "efficiency": 1.0, "from_year": first_year, "to_year": last_year,
                "note": note + f" {ADB_SOURCE}, Table 4. One way: Cambodia imports.",
            })
    return pd.DataFrame(rows)


def supply_points_table() -> pd.DataFrame:
    old = reference("supply_points").set_index("bus")
    rows = []
    for bus in ["LA", "TH"]:
        row = {"bus": bus, "active": True, "p_nom_mw": 5000.0}
        for year in PLAN_YEARS:
            row[f"price_{year}"] = IMPORT_PRICE
        row["tco2_per_mwh"] = old.loc[bus, "tco2_per_mwh"]
        row["annual_limit_gwh"] = np.nan
        row["note"] = (f"Price: ASSUMPTION, {IMPORT_PRICE:.0f} USD/MWh; the ADB report gives no import prices and "
                       "no take-or-pay volumes. p_nom_mw is high: the import links are the limit. "
                       + ("CO2: ASSUMPTION, 0 (Lao hydro)." if bus == "LA" else "CO2: Ember 2025, Thailand."))
        rows.append(row)
    return pd.DataFrame(rows)


def technology_costs_table() -> pd.DataFrame:
    """PyPSA technology-data for wind and batteries; the PDP's implied cost for solar."""
    costs = reference("technology_costs")
    solar_cost = implied_cost("Solar PV")
    is_solar_investment = (costs["technology"] == "solar") & (costs["parameter"] == "investment")
    for year in PLAN_YEARS:
        costs.loc[is_solar_investment, f"value_{year}"] = solar_cost
    costs.loc[is_solar_investment, "source"] = (
        f"{ADB_SOURCE}, Figure 5: the PDP's solar investment 2026-2040 (1,110 MUSD of 2019) over the 2,450 MW "
        f"it plans in those years = {solar_cost:,.0f} USD/kW, the same in every plan year.")
    return costs


def settings_table() -> dict:
    return {
        "plan_years": PLAN_YEARS,
        "costs.discount_rate": 0.08,
        "costs.battery_hours": 4,
    }


def issues_table(pdp_fixed: bool, hydro: pd.DataFrame) -> pd.DataFrame:
    plants = register()
    standing = plants[plants["status"].isin(["operating", "construction"])]
    by_carrier = standing.groupby("carrier")["mw"].sum()
    flows = glofas_hydro()
    operating_hydro = hydro[(hydro["status"] == "operating") & hydro["active"]]
    fleet_cf = operating_hydro["annual_gwh"].sum() / (operating_hydro["p_nom_mw"].sum() * 8.76)
    rows = [
        ("scope", "Cambodia is one node: no transmission limits inside the country (the PDP's Table 6 grid "
                  "plan is not modelled). Plan years 2030, 2035 and 2040 are solved one after another (myopic). "
                  "One weather year, 2013, for river flow, sunshine, wind and the demand shape."),
        ("scenario", "PDP Scenario 4: every Table 4 project at its year, on top of the plants standing; the model "
                     "may build nothing more, so any shortfall shows as unserved energy." if pdp_fixed else
                     "The model chooses solar, wind, batteries and gas from 2026. Fixed: the plants standing or being "
                     "built, the PDP's hydro and biomass at their years, and the Lao and Thai imports."),
        ("demand", "Demand shape: PyPSA-Earth's (GEGIS SSP2-RCP2.6, 2030, weather year 2013). Level: the PDP's medium "
                   "case with energy efficiency (Tables 2-3): 30,080 GWh / 4,910 MW in 2030, 41,579 / 6,783 in 2035, "
                   "54,597 / 8,903 in 2040. PyPSA-Earth's own level is 9.2 TWh in 2030 and 11.3 TWh in 2040, below "
                   "Cambodia's demand today, so only its shape is used (the user's choice, 2 December 2026)."),
        ("fleet", f"Plants standing or being built are entered plant by plant from GEM's Global Integrated Power "
                  f"Tracker (Sep 2026), with the WRI / ODC list for small hydro and biomass: coal "
                  f"{by_carrier.get('coal', 0):,.0f} MW, dual-fuel oil/LNG {by_carrier.get('hfo', 0):,.0f}, LNG "
                  f"{by_carrier.get('lng', 0):,.0f}, hydro {by_carrier.get('hydro', 0):,.0f}, solar "
                  f"{by_carrier.get('solar', 0):,.0f} (IRENA's 2024 total; GEM lists 516 MW by plant), biomass "
                  f"{by_carrier.get('biomass', 0):,.0f} MW."),
        ("fleet vs PDP", "GEM lists Botum Sakor coal (the PDP's Royal Group coal, 700 MW in 2023-24) as cancelled, "
                         "with 900 MW of LNG being built on the site for 2026-27; the model follows GEM. GEM has "
                         "800 MW of dual-fuel oil/LNG engines (C7, Kandal, Phnom Penh) where the PDP has 490 MW of "
                         "fuel oil."),
        ("hydro", f"Hydro energy is a simplified inflow model: each plant's GloFAS v4 river flow in 2013, with full "
                  f"output whenever the river carries its design flow (exceeded on 30% of the days of 2013) and in "
                  f"proportion below. Heads, turbine curves and storage are not known for most plants. The operating "
                  f"fleet comes out at a capacity factor of {fleet_cf:.2f} (EIA's national figure for 2021-2023: "
                  f"0.47). Each month's energy may be used at any hour of the month by a reservoir plant (100 MW "
                  f"or more); a smaller plant is held to the month's average flow. {len(flows)} plants have a "
                  "GloFAS analysis (input_analysis/hydro_basins.html)."),
        ("imports", f"Imports are the PDP's contracted MW (Laos 3,095 MW from 2029; Thailand 700 MW in 2030 and "
                    f"1,000 MW from 2033), at {IMPORT_PRICE:.0f} USD/MWh: an assumption. Take-or-pay terms are not "
                    "modelled, so the model buys only what is cheaper than its alternatives."),
        ("costs", "Solar and gas investment are the PDP's own (Figure 5, investment over MW added: about 450 and "
                  "750 USD/kW, USD of 2019). Wind and battery costs are PyPSA technology-data; fuel prices and "
                  "thermal costs are the CCG Starter Kit's. The PDP publishes no fuel prices."),
        ("batteries", f"The PDP's batteries are taken as {PDP_BATTERY_HOURS}-hour; batteries the model builds are 4-hour."),
        ("reliability", "The PDP plans for a 20% reserve margin over the dry-season peak. The model has no reserve "
                        "margin constraint: it meets every hour of one weather year at least cost."),
    ]
    return pd.DataFrame(rows, columns=["area", "issue"])


# =================================================================================================
# Writing a scenario
# =================================================================================================
SOURCE_FILES = {
    ADB / "table2_energy_demand_gwh.csv": "ADB PDP Table 2: energy demand forecast, GWh, all cases, 2022-2040.",
    ADB / "table3_peak_demand_mw.csv": "ADB PDP Table 3: peak demand forecast, MW, all cases, 2022-2040.",
    ADB / "table1_energy_demand_summary.csv": "ADB PDP Table 1: energy demand and growth rates.",
    ADB / "table4_generation_plan_scenario4.csv": "ADB PDP Table 4: generation and imports, Scenario 4 (the plan).",
    ADB / "table5_generation_plan_scenario5.csv": "ADB PDP Table 5: generation and imports, Scenario 5 (contingency).",
    ADB / "installed_capacity_stated.csv": "ADB PDP Executive Summary: installed capacity in 2030 and 2040.",
    ADB / "figure4_bar_labels.csv": "ADB PDP Figure 4: labelled bars of 2022 and 2025.",
    ADB / "fleet_before_2022.csv": "Worked out: the fleet standing before 2022 (stated 2030 less Table 4 additions).",
    ADB / "investment_generation_musd.csv": "ADB PDP Figure 5: generation investment, million USD of 2019.",
    ADB / "investment_transmission_musd.csv": "ADB PDP Figure 7: transmission investment, million USD of 2019.",
    ADB / "implied_unit_costs.csv": "Worked out: USD/kW implied by Figure 5 and the MW of Table 4.",
    REGISTER: "Every Cambodian generator: GEM (Sep 2026), WRI / ODC, PDP Table 4; MW, status, year, site.",
    GLOFAS_HYDRO: "Each hydro plant's GloFAS 2013 flow, design flow, energy per MW and monthly shares.",
}


def build_scenario(name: str, pdp_fixed: bool) -> input_tools.Inputs:
    plan = table4()
    fleet = fleet_before_2022()
    demand_curves, demands, targets = demand_tables()
    profiles = pd.read_csv(PROFILES).rename(columns={
        "KH_W solar": "solar west", "KH_W onwind": "onwind west", "KH_E solar": "solar east", "KH_E onwind": "onwind east"})
    hydro, monthly = hydro_table(plan)

    tables = {
        "regions": regions_table(),
        "demands": demands,
        "demand_curves": demand_curves,
        "demand_targets": targets,
        "hydro_plants": hydro,
        "hydro_monthly": monthly,
        "dispatchable_plants": dispatchable_table(plan, pdp_fixed),
        "renewable_plants": renewable_table(pdp_fixed),
        "storage_plants": storage_table(pdp_fixed),
        "candidates": candidates_table(pdp_fixed),
        "interconnections": interconnections_table(plan, fleet),
        "supply_points": supply_points_table(),
        "default_costs": reference("default_costs"),
        "technology_costs": technology_costs_table(),
        "renewable_profiles": profiles,
        "issues": issues_table(pdp_fixed, hydro),
    }

    folder = SCENARIOS / name
    if folder.exists():
        shutil.rmtree(folder)
    scratch = input_tools.Inputs(tables=tables, settings=settings_table())
    input_tools.write_scenario(scratch, folder)

    # the data the scenario was made from, carried into every run's report
    sources = folder / "sources"
    sources.mkdir()
    for path in SOURCE_FILES:
        shutil.copy2(path, sources / path.name)
    pd.DataFrame({"file": [path.name for path in SOURCE_FILES], "what": list(SOURCE_FILES.values())}).to_csv(
        sources / "descriptions.csv", index=False)

    # read back and checked, so that what is checked is what a user will run
    scenario = input_tools.read_scenario(folder)
    problems = input_tools.check_inputs(scenario, settings.make_config(scenario.settings))
    for problem in problems:
        print(f"  note: {problem}")
    return scenario


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the PyPSA-KH scenarios from the ADB PDP data.")
    parser.add_argument("--force", action="store_true", help="overwrite the scenarios (edits are lost)")
    chosen = parser.parse_args()
    if (SCENARIOS / "baseline").exists() and not chosen.force:
        raise SystemExit("scenario_data/baseline exists. Give --force to rebuild it from the sources.")

    baseline = build_scenario("baseline", pdp_fixed=False)
    build_scenario("pdp_scenario4", pdp_fixed=True)
    workbook.write_workbook(baseline, WORKBOOK)
    print(f"Wrote {SCENARIOS / 'baseline'}, {SCENARIOS / 'pdp_scenario4'} and {WORKBOOK}")
    for table_name, table in baseline.tables.items():
        print(f"  {table_name:22s} {len(table):6,d} rows")


if __name__ == "__main__":
    main()
