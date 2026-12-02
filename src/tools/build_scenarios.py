"""Build the PyPSA-KH scenarios from the ADB summary of the Power Development Master Plan 2022-2040.

    python src/tools/build_scenarios.py            (refuses to overwrite: give --force)

Writes
    scenario_data/baseline/          the model chooses what is built from 2026 on (solar, wind,
                                     batteries, gas); everything the PDP has committed or contracted
                                     is fixed (coal, hydro, biomass, imports, plants online by 2025)
    scenario_data/pdp_scenario4/     the PDP's Scenario 4 exactly: every plant of Table 4 at its year,
                                     and nothing else may be built
    scenario_data/pypsa_kh_inputs.xlsx   the baseline as an Excel workbook
Each scenario folder also gets sources/: the digitised ADB tables, which the report carries.

Cambodia is ONE node (KH), with no internal grid limits. Laos and Thailand are the neighbours it
imports from; each import phase of the PDP is one one-way link from its year.

Where the numbers come from
---------------------------
    the ADB report (fixed_data/adb_pdp_2022_2040/, made by digitise_adb_pdp.py)
        demand        Tables 2 and 3: energy and peak of every year, medium growth with energy
                      efficiency (the demand of the PDP's Scenario 4)
        plants        Table 4: every project, its year, technology and MW
        fleet         the fleet standing before 2022, worked out from the report's 2030 capacity
        imports       Table 4: the Lao and Thai import phases (MW and year)
        costs         Figure 5: investment per MW added, for solar and gas (CCGT/ICE)
    reference tables kept from the earlier two-node model (fixed_data/reference/)
        the hourly demand shape (GEGIS, scaled to the PDP's 2025), the existing hydro plants by
        name, the hydro monthly shares (ERA5 runoff 2013), solar and wind profiles (ERA5 2013),
        renewable potentials, fuel prices and thermal costs (CCG Starter Kit), solar, wind and
        battery costs (PyPSA technology-data), CO2 factors of imports

The ADB report gives no hydro energy, no fuel or import prices and no plant performance; those come
from the reference tables and are listed in the issues table, which the report shows.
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

ADB = ROOT / "fixed_data" / "adb_pdp_2022_2040"
REFERENCE = ROOT / "fixed_data" / "reference"
PROFILES = ROOT / "fixed_data" / "renewable_profiles_2013.csv"
SCENARIOS = ROOT / "scenario_data"
WORKBOOK = SCENARIOS / "pypsa_kh_inputs.xlsx"

ADB_SOURCE = "ADB TA 52096-001 (Feb 2024), Cambodia PDP 2022-2040"
PLAN_YEARS = [2030, 2035, 2040]
BASE_YEAR = 2025                        # the demand shape is scaled to the PDP's 2025
BUS = "KH"

# ---- assumptions (each is repeated in the issues table) ---------------------------------------------
HYDRO_CAPACITY_FACTOR = 0.47            # EIA national hydro generation 2021-2023 (5.58 TWh) over 1,342 MW
RESERVOIR_FROM_MW = 100                 # a hydro plant of at least this size has a reservoir
IMPORT_PRICE = 60.0                     # USD/MWh for every neighbour: no contract price is published
PDP_BATTERY_HOURS = 2                   # the PDP's batteries: Figure 5 implies about 770 USD/kW
LINK_PRICE = 0.1                        # USD/MWh on every link: stops power going round in circles

# Provinces east of the Mekong take the east weather profiles and the Sesan hydro shares
EAST_PROVINCES = {"Stung Treng", "Ratanakiri", "Mondulkiri", "Kratie", "Prey Veng", "Svay Rieng", "Tbong Khmum"}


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


def demand_tables() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The national hourly curve of 2025, the demands row, and the PDP's energy and peak by year."""
    curves = reference("demand_curves")
    national = curves["demand_2025_KH_W"] + curves["demand_2025_KH_E"]
    demand_curves = pd.DataFrame({"hour": curves["hour"], "Cambodia 2025": national.round(2)})

    energy = adb("table2_energy_demand_gwh").set_index("year")["medium_with_ee_gwh"]
    peak = adb("table3_peak_demand_mw").set_index("year")["medium_with_ee_mw"]

    # the growth rates are kept for any year without a target: the PDP's average 2025-2040
    years = 2040 - BASE_YEAR
    energy_rate = ((energy[2040] / energy[BASE_YEAR]) ** (1 / years) - 1) * 100
    peak_rate = ((peak[2040] / peak[BASE_YEAR]) ** (1 / years) - 1) * 100
    demands = pd.DataFrame([{
        "name": "Cambodia", "active": True, "bus": BUS, "curve": "Cambodia 2025", "base_year": BASE_YEAR,
        "energy_growth_pct": round(energy_rate, 2), "peak_growth_pct": round(peak_rate, 2),
        "min_growth_pct": round(peak_rate, 2),
        "note": (f"Shape: GEGIS synthetic hourly demand, scaled to the PDP's 2025 ({energy[BASE_YEAR]:,} GWh, "
                 f"{peak[BASE_YEAR]:,} MW). Each year's energy and peak: demand_targets ({ADB_SOURCE}, Tables 2-3, "
                 "medium growth with energy efficiency). The rates are the PDP's average 2025-2040, used only "
                 "for a year that has no target."),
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


def hydro_table(plan: pd.DataFrame) -> pd.DataFrame:
    """The hydro plants standing before 2022 (by name) and the PDP's new dams (Table 4)."""
    standing = reference("hydro_plants")
    standing = standing[standing["status"] == "operating"].copy()

    rows = []
    for _, plant in standing.iterrows():
        rows.append({
            "plant": plant["plant"], "active": True, "status": "operating", "bus": BUS,
            "latitude": plant["latitude"], "longitude": plant["longitude"], "p_nom_mw": plant["p_nom_mw"],
            "commissioning_year": np.nan, "decommissioning_year": np.nan,
            "monthly_profile": plant["monthly_profile"],
            "source": "Plant: WRI / Open Development Cambodia list. The ADB report gives the fleet only as a "
                      "total (1,328 MW before 2022).",
        })
    for _, project in plan[plan["technology"] == "Hydro"].iterrows():
        rows.append({
            "plant": project["plant"], "active": True, "status": project["status"], "bus": BUS,
            "latitude": np.nan, "longitude": np.nan, "p_nom_mw": project["capacity_mw"],
            "commissioning_year": project["year_online"], "decommissioning_year": np.nan,
            "monthly_profile": "sesan" if project["side"] == "east" else "cardamom",
            "source": f"{ADB_SOURCE}, Table 4 ({project['province']}).",
        })

    table = pd.DataFrame(rows)
    table["kind"] = np.where(table["p_nom_mw"] >= RESERVOIR_FROM_MW, "reservoir", "run_of_river")
    # the monthly profile columns are named "<area> reservoir" and "<area> run of river"
    area = table["monthly_profile"].str.split(" ").str[0]
    table["monthly_profile"] = area + " " + table["kind"].str.replace("_", " ")
    table["annual_gwh"] = (table["p_nom_mw"] * 8.76 * HYDRO_CAPACITY_FACTOR).round(1)
    table["note"] = (f"annual_gwh: ASSUMPTION, capacity factor {HYDRO_CAPACITY_FACTOR} (EIA national hydro "
                     "generation 2021-2023 over the fleet). kind: ASSUMPTION, 100 MW or more has a reservoir. "
                     "Monthly shares: ERA5 runoff 2013 of its river area (Sesan east of the Mekong, Cardamoms west).")
    columns = ["plant", "active", "status", "bus", "latitude", "longitude", "p_nom_mw", "commissioning_year",
               "decommissioning_year", "annual_gwh", "kind", "monthly_profile", "note", "source"]
    return table[columns]


def dispatchable_table(plan: pd.DataFrame, fleet: dict, pdp_fixed: bool) -> pd.DataFrame:
    """Coal, oil, biomass and gas: the fleet before 2022, Table 4's projects, and the gas candidate."""
    rows = []

    def add(plant, carrier, status, mw, year, note, source, active=True, extendable=False, overnight=np.nan):
        rows.append({
            "plant": plant, "active": active, "carrier": carrier, "status": status, "bus": BUS,
            "latitude": np.nan, "longitude": np.nan, "p_nom_mw": mw, "extendable": extendable,
            "p_nom_min_mw": np.nan, "p_nom_max_mw": np.nan, "commissioning_year": year,
            "decommissioning_year": np.nan, "efficiency": np.nan, "tco2_per_mwh_th": np.nan,
            "availability": np.nan, "min_stable_share": np.nan, "annual_limit_gwh": np.nan,
            "fuel_usd_per_mwh_th": np.nan, "vom_usd_per_mwh": np.nan, "fom_pct_per_year": np.nan,
            "overnight_usd_per_kw": overnight, "lifetime_years": np.nan, "note": note, "source": source,
        })

    fleet_note = "The ADB report gives the fleet before 2022 only as a total: one row stands for all of it."
    fleet_source = f"{ADB_SOURCE}: stated 2030 capacity less the Table 4 additions to 2030."
    add("Coal fleet before 2022", "coal", "operating", fleet["Coal"], np.nan, fleet_note, fleet_source)
    add("Fuel oil fleet before 2022", "hfo", "operating", fleet["Fuel Oil"], np.nan,
        fleet_note + " Costs: heavy fuel oil.", fleet_source)
    add("Biomass fleet before 2022", "biomass", "operating", fleet["Biomass"], np.nan, fleet_note, fleet_source)

    carriers = {"Coal": "coal", "Biomass": "biomass", "CCGT/ICE": "lng"}
    for _, project in plan[plan["technology"].isin(carriers)].iterrows():
        is_gas = project["technology"] == "CCGT/ICE"
        note = f"{project['province']}."
        if is_gas:
            note += (" The PDP leaves the technology open (CCGT or engines); costed as a CCGT on LNG. "
                     + ("" if pdp_fixed else "Switched off: in this scenario the model decides on gas."))
        add(project["plant"], carriers[project["technology"]], project["status"], project["capacity_mw"],
            project["year_online"], note, f"{ADB_SOURCE}, Table 4.", active=(pdp_fixed or not is_gas))

    gas_cost = implied_cost("CCGT/ICE")
    add("New gas (CCGT/ICE)", "lng", "candidate", 0.0, 2030,
        f"The model may build gas from 2030. Overnight cost: {gas_cost:,.0f} USD/kW, the PDP's gas investment "
        "(Figure 5, 676 MUSD) over the 900 MW it plans." + ("" if not pdp_fixed else " Switched off: PDP plan only."),
        f"{ADB_SOURCE}, Figure 5.", active=not pdp_fixed, extendable=True, overnight=gas_cost)
    add("New coal", "coal", "candidate", 0.0, 2030,
        "Switched off: the PDP builds no coal beyond the plants committed by 2024.",
        "PDP policy (ADB report, page 2).", active=False, extendable=True)
    return pd.DataFrame(rows)


def renewable_table(plan: pd.DataFrame, fleet: dict, pdp_fixed: bool) -> pd.DataFrame:
    """Solar standing before 2022 and Table 4's solar projects (PDP wind: none in Scenario 4)."""
    rows = [{
        "plant": "Solar fleet before 2022", "active": True, "carrier": "solar", "status": "operating", "bus": BUS,
        "latitude": np.nan, "longitude": np.nan, "p_nom_mw": fleet["Solar PV"], "commissioning_year": np.nan,
        "decommissioning_year": np.nan, "profile": "solar west",
        "note": "The ADB report gives the fleet before 2022 only as a total.",
        "source": f"{ADB_SOURCE}: stated 2030 capacity less the Table 4 additions to 2030.",
    }]
    for _, project in plan[plan["technology"] == "Solar PV"].iterrows():
        committed = project["year_online"] <= BASE_YEAR
        note = f"{project['province']}."
        if not committed and not pdp_fixed:
            note += " Switched off: in this scenario the model decides on solar from 2026."
        rows.append({
            "plant": project["plant"], "active": committed or pdp_fixed, "carrier": "solar",
            "status": project["status"], "bus": BUS, "latitude": np.nan, "longitude": np.nan,
            "p_nom_mw": project["capacity_mw"], "commissioning_year": project["year_online"],
            "decommissioning_year": np.nan, "profile": f"solar {project['side']}", "note": note,
            "source": f"{ADB_SOURCE}, Table 4.",
        })
    return pd.DataFrame(rows)


def storage_table(plan: pd.DataFrame, pdp_fixed: bool) -> pd.DataFrame:
    rows = []
    for _, project in plan[plan["technology"] == "BESS"].iterrows():
        committed = project["year_online"] <= BASE_YEAR
        note = (f"storage_hours: ASSUMPTION, {PDP_BATTERY_HOURS} h; the PDP gives MW only, and its battery "
                "investment (Figure 5) is about 770 USD per kW, which buys about 2 hours at today's prices.")
        if not committed and not pdp_fixed:
            note += " Switched off: in this scenario the model decides on batteries from 2026."
        rows.append({
            "plant": project["plant"], "active": committed or pdp_fixed, "carrier": "battery",
            "status": project["status"], "bus": BUS, "latitude": np.nan, "longitude": np.nan,
            "p_nom_mw": project["capacity_mw"], "storage_hours": PDP_BATTERY_HOURS, "round_trip_efficiency": np.nan,
            "commissioning_year": project["year_online"], "decommissioning_year": np.nan,
            "note": note, "source": f"{ADB_SOURCE}, Table 4.",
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


def issues_table(fleet: dict, pdp_fixed: bool) -> pd.DataFrame:
    rows = [
        ("scope", "Cambodia is one node: no transmission limits inside the country (the PDP's Table 6 grid "
                  "plan is not modelled). Plan years 2030, 2035 and 2040 are solved one after another (myopic)."),
        ("scenario", "PDP Scenario 4 fixed: every Table 4 project at its year; the model may build nothing more, "
                     "so any shortfall shows as unserved energy." if pdp_fixed else
                     "The model chooses solar, wind, batteries and gas from 2026. Fixed: the fleet before 2022, coal, "
                     "hydro and biomass as in the PDP, the plants online by 2025, and the Lao and Thai imports."),
        ("demand", "Demand is the PDP's medium case with energy efficiency (Tables 2-3), the demand of Scenario 4: "
                   "30,080 GWh / 4,910 MW in 2030, 41,579 / 6,783 in 2035, 54,597 / 8,903 in 2040. The hourly shape "
                   "is synthetic (GEGIS), not EDC's measured load."),
        ("fleet", f"The ADB report does not list the plants standing before 2022. Their totals are worked out from "
                  f"the 2030 capacity it states: coal {fleet['Coal']:.0f}, hydro {fleet['Hydro']:.0f}, fuel oil "
                  f"{fleet['Fuel Oil']:.0f}, solar {fleet['Solar PV']:.0f}, biomass {fleet['Biomass']:.0f} MW, "
                  f"Lao imports {fleet['Laos Imports']:.0f} MW. Hydro is entered by plant (1,342 MW, from the WRI "
                  "list), the others as one row each."),
        ("hydro", f"The report gives no hydro energy. Every plant makes MW x {HYDRO_CAPACITY_FACTOR} (EIA national "
                  "hydro generation 2021-2023), spread over the months by ERA5 runoff of 2013. One weather year."),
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
    "table2_energy_demand_gwh.csv": "ADB PDP Table 2: energy demand forecast, GWh, all cases, 2022-2040.",
    "table3_peak_demand_mw.csv": "ADB PDP Table 3: peak demand forecast, MW, all cases, 2022-2040.",
    "table1_energy_demand_summary.csv": "ADB PDP Table 1: energy demand and growth rates.",
    "table4_generation_plan_scenario4.csv": "ADB PDP Table 4: generation and imports, Scenario 4 (the plan).",
    "table5_generation_plan_scenario5.csv": "ADB PDP Table 5: generation and imports, Scenario 5 (contingency).",
    "installed_capacity_stated.csv": "ADB PDP Executive Summary: installed capacity in 2030 and 2040.",
    "figure4_bar_labels.csv": "ADB PDP Figure 4: labelled bars of 2022 and 2025.",
    "fleet_before_2022.csv": "Worked out: the fleet standing before 2022 (stated 2030 less Table 4 additions).",
    "investment_generation_musd.csv": "ADB PDP Figure 5: generation investment, million USD of 2019.",
    "investment_transmission_musd.csv": "ADB PDP Figure 7: transmission investment, million USD of 2019.",
    "implied_unit_costs.csv": "Worked out: USD/kW implied by Figure 5 and the MW of Table 4.",
}


def build_scenario(name: str, pdp_fixed: bool) -> input_tools.Inputs:
    plan = table4()
    fleet = fleet_before_2022()
    demand_curves, demands, targets = demand_tables()
    profiles = pd.read_csv(PROFILES).rename(columns={
        "KH_W solar": "solar west", "KH_W onwind": "onwind west", "KH_E solar": "solar east", "KH_E onwind": "onwind east"})
    monthly = reference("hydro_monthly")

    tables = {
        "regions": regions_table(),
        "demands": demands,
        "demand_curves": demand_curves,
        "demand_targets": targets,
        "hydro_plants": hydro_table(plan),
        "hydro_monthly": monthly,
        "dispatchable_plants": dispatchable_table(plan, fleet, pdp_fixed),
        "renewable_plants": renewable_table(plan, fleet, pdp_fixed),
        "storage_plants": storage_table(plan, pdp_fixed),
        "candidates": candidates_table(pdp_fixed),
        "interconnections": interconnections_table(plan, fleet),
        "supply_points": supply_points_table(),
        "default_costs": reference("default_costs"),
        "technology_costs": technology_costs_table(),
        "renewable_profiles": profiles,
        "issues": issues_table(fleet, pdp_fixed),
    }

    folder = SCENARIOS / name
    if folder.exists():
        shutil.rmtree(folder)
    scratch = input_tools.Inputs(tables=tables, settings=settings_table())
    input_tools.write_scenario(scratch, folder)

    # the ADB data the scenario was made from, carried into every run's report
    sources = folder / "sources"
    sources.mkdir()
    for file_name in SOURCE_FILES:
        shutil.copy2(ADB / file_name, sources / file_name)
    pd.DataFrame({"file": list(SOURCE_FILES), "what": list(SOURCE_FILES.values())}).to_csv(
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
