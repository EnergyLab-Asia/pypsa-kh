"""The results report: one self-contained HTML page per run, made from the run's CSV files.

    python -m pypsa_kh.report results/baseline      ->  results/baseline/report.html

The page works offline (the chart library is inside it). It covers every plan year, with a selector
for the year and for the area. The layout and the charts are in
report_template.html; this file only reads the CSV files and prepares the numbers.

The page also carries every input and result file of the run, packed inside it: the section
"All data" shows any of them as a table and saves it as a CSV file. So the one HTML file is a
complete record of the run. Only the solved PyPSA networks (networks/*.nc) are left out.

Because it reads only what is on disk (tables/, hourly/, inputs_used/, manifest.json), the report
can be made again at any time, also after the CSV files were looked at or filtered elsewhere.
"""
from __future__ import annotations

import base64
import gzip
import html
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from plotly.offline import get_plotlyjs

from .tables import TABLES

TEMPLATE = Path(__file__).with_name("report_template.html")

# The house technology colours of asean-energy-model, in stack order
COLOURS = {
    "Hydro": "#1BAF7A",
    "Coal": "#96570F",
    "Gas": "#C2410C",
    "Oil": "#7C3AED",
    "Biomass": "#008300",
    "Solar": "#EDA100",
    "Wind": "#2A78D6",
    "Battery": "#E87BA4",
    "Imports": "#6B7280",
    "Transfers": "#C9CED6",
    "Unserved": "#262626",
}
TECHNOLOGY_ORDER = ["Hydro", "Coal", "Gas", "Oil", "Biomass", "Solar", "Wind", "Battery", "Imports", "Unserved"]

# The columns of hourly/dispatch_<year>.csv that are drawn, and the name each is shown under
SUPPLY_COLUMNS = ["Hydro", "Coal", "Gas", "Oil", "Biomass", "Solar", "Wind", "Battery discharge", "Imports",
                  "Transfers in", "Unserved"]
USE_COLUMNS = ["Battery charge", "Exports", "Transfers out"]
SHOWN_AS = {"Battery discharge": "Battery", "Battery charge": "Battery", "Transfers in": "Transfers",
            "Transfers out": "Transfers", "Exports": "Imports"}

# Input tables shown in the report's last section, with the columns that are worth a reader's time
INPUT_TABLES = {
    "demands": ["name", "bus", "base_year", "energy_growth_pct", "peak_growth_pct", "min_growth_pct", "note"],
    "demand_targets": None,
    "hydro_plants": ["plant", "active", "status", "bus", "p_nom_mw", "commissioning_year", "annual_gwh", "kind",
                     "monthly_profile", "note"],
    "dispatchable_plants": ["plant", "active", "carrier", "status", "bus", "p_nom_mw", "extendable", "p_nom_max_mw",
                            "commissioning_year", "decommissioning_year", "note"],
    "renewable_plants": ["plant", "active", "carrier", "status", "bus", "p_nom_mw", "commissioning_year", "profile"],
    "storage_plants": ["plant", "active", "status", "bus", "p_nom_mw", "storage_hours", "commissioning_year"],
    "candidates": ["candidate", "active", "bus", "carrier", "p_nom_min_mw", "p_nom_max_mw", "note"],
    "interconnections": ["link", "connection", "active", "bus0", "bus1", "p_nom_mw", "marginal_cost_usd_per_mwh",
                         "efficiency", "from_year", "note"],
    "supply_points": None,          # None: every column
    "default_costs": None,
    "technology_costs": None,
}


# What each result table of tables/ holds (shown in the section "All data")
RESULT_TABLES = {
    "system": "One row per plan year: demand, cost, imports, emissions, shares.",
    "capacity": "MW of every component: existing, built in earlier years, built this year.",
    "plants": "One row per plant and plan year: MW, GWh, capacity factor.",
    "generation": "GWh, capacity factor, curtailment, running cost and market value of every generator.",
    "hydro": "Monthly hydro budget and use per plant.",
    "links": "Energy, use and hours at the limit of every one-way link.",
    "regions": "Energy balance and mean price of every node.",
    "monthly": "GWh by technology and month.",
    "cost_parts": "The year's cost in parts.",
    "vintages": "What the model built: plant, year, MW, cost per MW per year, lifetime.",
    "demand_summary": "Energy, peak, minimum and load factor of demand per node and year.",
    "input_costs": "The costs the model used, per plan year.",
    "timings": "How long each plan year took to build and solve.",
}

# What each kind of hourly file holds; the files are hourly/<kind>_<year>.csv
HOURLY_FILES = {
    "dispatch": "MW by technology per time step, for Cambodia and each node, with demand and price.",
    "generators": "MW of every generator per time step.",
    "storage": "Battery power per time step, MW (positive is discharge).",
    "state_of_charge": "Energy held in every battery per time step, MWh.",
    "links": "MW sent into every one-way link per time step.",
    "demand": "Demand of every node per time step, MW.",
    "prices": "Marginal price of every node per time step, USD/MWh.",
}


# =================================================================================================
# Turning tables into JSON
# =================================================================================================
def clean(value):
    """A value that JSON can hold."""
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return round(float(value), 5) if np.isfinite(value) else None
    if value is None or value is pd.NA:
        return None
    return str(value)


def records(table: pd.DataFrame, columns: list[str] | None = None) -> list[dict]:
    """A table as a list of rows."""
    if columns is not None:
        table = table[[column for column in columns if column in table.columns]]
    rows = []
    for values in table.itertuples(index=False):
        row = {}
        for column, value in zip(table.columns, values):
            row[str(column)] = clean(value)
        rows.append(row)
    return rows


def whole_numbers(values) -> list[int]:
    """An hourly series in whole MW, to keep the file small."""
    return np.rint(np.nan_to_num(np.asarray(values, dtype=float))).astype(int).tolist()


def one_decimal(values) -> list[float]:
    """An hourly series with one decimal (prices)."""
    return np.round(np.nan_to_num(np.asarray(values, dtype=float)), 1).tolist()


# =================================================================================================
# Reading a run
# =================================================================================================
def read_tables(folder: Path) -> dict[str, pd.DataFrame]:
    """Every CSV of tables/, by file name."""
    tables = {}
    for path in sorted((folder / "tables").glob("*.csv")):
        try:
            tables[path.stem] = pd.read_csv(path)
        except pd.errors.EmptyDataError:
            tables[path.stem] = pd.DataFrame()
    return tables


def read_input_tables(folder: Path) -> dict[str, pd.DataFrame]:
    """The input tables the run used (inputs_used/inputs/<table>.csv), the hourly ones left out."""
    tables = {}
    for path in sorted((folder / "inputs_used" / "inputs").glob("*.csv")):
        if path.stem in ("demand_curves", "renewable_profiles"):
            continue
        try:
            tables[path.stem] = pd.read_csv(path)
        except pd.errors.EmptyDataError:
            tables[path.stem] = pd.DataFrame()
    return tables


def packed(path: Path) -> dict:
    """A CSV file ready to travel inside the page: its size, and its text gzipped and written as base64."""
    raw = path.read_bytes()
    lines = raw.splitlines()
    header = lines[0].decode("utf-8-sig") if lines else ""
    return {
        "rows": max(len(lines) - 1, 0),
        "columns": len(header.split(",")) if header else 0,
        "kb": round(len(raw) / 1024),
        "data": base64.b64encode(gzip.compress(raw, compresslevel=9)).decode("ascii"),
    }


def data_files(folder: Path, plan_years: list[int]) -> list[dict]:
    """Every input and result CSV file of the run, in the order the page lists them."""
    purposes = {table.name: table.purpose for table in TABLES}
    files = []

    def add(group: str, path: Path, what: str) -> None:
        if path.exists():
            files.append({"group": group, "file": path.relative_to(folder).as_posix(), "what": what, **packed(path)})

    # ---- inputs: the settings, then every input table in the order of tables.py ----
    used = folder / "inputs_used"
    add("Inputs", used / "settings.csv", purposes.get("settings", "The settings of the run."))
    for table in TABLES:
        if table.name != "settings":
            add("Inputs", used / "inputs" / f"{table.name}.csv", table.purpose)

    # ---- the source data the inputs were made from (scenario_data/<name>/sources/), if any ----
    sources = used / "sources"
    descriptions = {}
    if (sources / "descriptions.csv").exists():
        listing = pd.read_csv(sources / "descriptions.csv")
        descriptions = dict(zip(listing["file"], listing["what"]))
    for path in sorted(sources.glob("*.csv")):
        if path.name != "descriptions.csv":
            add("Sources", path, descriptions.get(path.name, ""))

    # ---- result tables: the described ones first, then any other ----
    listed = [folder / "tables" / f"{name}.csv" for name in RESULT_TABLES]
    others = [path for path in sorted((folder / "tables").glob("*.csv")) if path not in listed]
    for path in listed + others:
        add("Result tables (every plan year)", path, RESULT_TABLES.get(path.stem, ""))

    # ---- hourly results: one group per plan year ----
    for year in plan_years:
        for kind, what in HOURLY_FILES.items():
            add(f"Hourly results {year}", folder / "hourly" / f"{kind}_{year}.csv", what)
    return files


def hourly_views(folder: Path, year: int) -> dict:
    """The dispatch of one plan year, per area: supply and use by technology, demand and price.

    Read from hourly/dispatch_<year>.csv. Columns that are zero in every hour are left out.
    """
    table = pd.read_csv(folder / "hourly" / f"dispatch_{year}.csv", parse_dates=["snapshot"])
    views = {}
    for area, part in table.groupby("area", sort=False):
        part = part.sort_values("snapshot")
        view = {"supply": {}, "use": {}}
        for column in SUPPLY_COLUMNS:
            if column in part.columns and part[column].abs().max() > 0.5:
                view["supply"][SHOWN_AS.get(column, column)] = whole_numbers(part[column])
        for column in USE_COLUMNS:
            if column in part.columns and part[column].abs().max() > 0.5:
                view["use"][SHOWN_AS.get(column, column)] = whole_numbers(part[column])
        view["demand"] = whole_numbers(part["Demand"])
        view["price"] = one_decimal(part["Price"])
        views[area] = view

    snapshots = table.loc[table["area"] == table["area"].iloc[0], "snapshot"].sort_values()
    step_hours = 1
    if len(snapshots) > 1:
        step_hours = int((snapshots.iloc[1] - snapshots.iloc[0]).total_seconds() // 3600)
    return {"start": str(snapshots.iloc[0]), "step_hours": step_hours, "month": snapshots.dt.month.tolist(),
            "hour": snapshots.dt.hour.tolist(), "areas": views}


def node_prices(folder: Path, year: int, buses: list[str]) -> dict:
    """The hourly marginal price of each Cambodian node (hourly/prices_<year>.csv)."""
    table = pd.read_csv(folder / "hourly" / f"prices_{year}.csv")
    return {bus: one_decimal(table[bus]) for bus in buses if bus in table.columns}


# =================================================================================================
# Findings: the sentences at the top of the report
# =================================================================================================
def findings(tables: dict, plan_years: list[int]) -> list[str]:
    """What a reader should take away, written from the tables."""
    system = tables["system"].set_index("plan_year")
    capacity = tables["capacity"]
    links = tables["links"]
    first = plan_years[0]
    last = plan_years[-1]
    lines = []

    # ---- demand and cost ----------------------------------------------------------------------------
    lines.append(
        f"Demand grows from {system.at[first, 'demand_gwh'] / 1000:,.1f} TWh and {system.at[first, 'peak_demand_mw']:,.0f} MW "
        f"in {first} to {system.at[last, 'demand_gwh'] / 1000:,.1f} TWh and {system.at[last, 'peak_demand_mw']:,.0f} MW in {last}."
    )
    lines.append(
        f"The system costs {system.at[first, 'cost_musd']:,.0f} million USD a year in {first} "
        f"({system.at[first, 'cost_usd_per_mwh']:.0f} USD/MWh) and {system.at[last, 'cost_musd']:,.0f} million in {last} "
        f"({system.at[last, 'cost_usd_per_mwh']:.0f} USD/MWh), without the capital of plants that already stand."
    )

    # ---- what is built ------------------------------------------------------------------------------
    built = capacity[capacity["built_this_year_mw"] > 0.5]
    for year in plan_years:
        in_year = built[built["plan_year"] == year].groupby("technology")["built_this_year_mw"].sum()
        in_year = in_year.sort_values(ascending=False)
        if in_year.empty:
            lines.append(f"{year}: the model builds nothing.")
            continue
        parts = [f"{mw:,.0f} MW of {name.lower()}" for name, mw in in_year.items()]
        lines.append(f"{year}: the model builds {', '.join(parts)}.")

    # ---- the mix at the end -------------------------------------------------------------------------
    lines.append(
        f"Renewables supply {system.at[first, 'renewable_share_pct']:.0f}% in {first} and "
        f"{system.at[last, 'renewable_share_pct']:.0f}% in {last}; imports {system.at[first, 'import_share_pct']:.0f}% and "
        f"{system.at[last, 'import_share_pct']:.0f}%. Emissions go from {system.at[first, 'emissions_total_mt']:.1f} to "
        f"{system.at[last, 'emissions_total_mt']:.1f} Mt CO2 a year, imports included "
        f"({system.at[first, 'emissions_kg_per_mwh']:.0f} to {system.at[last, 'emissions_kg_per_mwh']:.0f} kg per MWh of demand)."
    )

    # ---- adequacy -----------------------------------------------------------------------------------
    short = system[system["unserved_gwh"] > 0.05]
    if short.empty:
        lines.append("Demand is met in every hour of every plan year.")
    else:
        parts = [f"{year}: {row['unserved_gwh']:,.1f} GWh over {int(row['unserved_hours'])} hours" for year, row in short.iterrows()]
        lines.append("Demand is NOT fully met: " + "; ".join(parts) + ".")

    # ---- congestion ---------------------------------------------------------------------------------
    busy = links[(links["plan_year"] == last) & (links["hours_full"] > 876)]
    if not busy.empty:
        parts = [f"{row['link']} ({int(row['hours_full']):,} hours)" for _, row in busy.iterrows()]
        lines.append(f"Links at their limit for more than a tenth of {last}: " + ", ".join(parts) + ".")

    curtailed = system.at[last, "curtailed_gwh"]
    if curtailed > 1:
        lines.append(f"{curtailed:,.0f} GWh of solar and wind is curtailed in {last}.")
    return lines


# =================================================================================================
# The PDP's capacity beside the model's (when the run carries the ADB source tables)
# =================================================================================================
# The ADB report's technologies, and the model's technology each is compared with
PDP_TECHNOLOGIES = {"Coal": "Coal", "Hydro": "Hydro", "Fuel Oil": "Oil", "CCGT/ICE": "Gas", "Biomass": "Biomass",
                    "Solar PV": "Solar", "Wind": "Wind", "BESS": "Battery", "Laos Imports": "Imports",
                    "Thailand Imports": "Imports"}


def pdp_comparison(folder: Path, tables: dict, plan_years: list[int], domestic: list[str]) -> list[dict]:
    """MW by technology in each plan year: the PDP's Scenario 4 and the model's. Empty without the sources.

    The PDP's MW are the fleet standing before 2022 plus the Table 4 projects online by the year.
    Imports are MW of import capacity (the links into Cambodia), not plants.
    """
    sources = folder / "inputs_used" / "sources"
    if not (sources / "table4_generation_plan_scenario4.csv").exists():
        return []
    plan = pd.read_csv(sources / "table4_generation_plan_scenario4.csv")
    fleet = pd.read_csv(sources / "fleet_before_2022.csv")

    capacity = tables["capacity"]
    capacity = capacity[capacity["bus"].isin(domestic)]
    links = tables["links"]
    imports = links[links["bus1"].isin(domestic) & ~links["bus0"].isin(domestic)]

    rows = []
    for technology in dict.fromkeys(PDP_TECHNOLOGIES.values()):
        names = [name for name, shown in PDP_TECHNOLOGIES.items() if shown == technology]
        row = {"technology": technology}
        for year in plan_years:
            pdp = fleet.loc[fleet["technology"].isin(names), "capacity_mw"].sum()
            pdp += plan.loc[plan["technology"].isin(names) & (plan["year_online"] <= year), "capacity_mw"].sum()
            if technology == "Imports":
                model = imports.loc[imports["plan_year"] == year, "p_nom_mw"].sum()
            else:
                in_year = capacity[(capacity["plan_year"] == year) & (capacity["technology"] == technology)]
                model = in_year["mw"].sum()
            row[f"pdp_{year}"] = float(pdp)
            row[f"model_{year}"] = float(model)
        rows.append(row)
    return rows


# =================================================================================================
# The page
# =================================================================================================
def report_data(folder: Path) -> dict:
    """Everything the page shows, as one JSON-ready dictionary."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    config = manifest["config"]
    plan_years = [int(year) for year in config["plan_years"]]
    tables = read_tables(folder)
    inputs = read_input_tables(folder)

    regions = inputs["regions"]
    is_domestic = regions["domestic"].astype(str).str.upper() == "TRUE"
    domestic = list(regions.loc[is_domestic, "bus"])
    labels = dict(zip(regions["bus"], regions["label"]))
    areas = [{"key": "KH", "label": "Cambodia"}]
    for bus in domestic:
        if bus != "KH":                 # a one-node model's node is Cambodia itself
            areas.append({"key": bus, "label": labels[bus]})

    hourly = {}
    prices = {}
    for year in plan_years:
        hourly[str(year)] = hourly_views(folder, year)
        prices[str(year)] = node_prices(folder, year, domestic)

    shown_inputs = {}
    for name, columns in INPUT_TABLES.items():
        if name in inputs and not inputs[name].empty:
            shown_inputs[name] = records(inputs[name], columns)

    settings_rows = []
    if (folder / "inputs_used" / "settings.csv").exists():
        settings_rows = records(pd.read_csv(folder / "inputs_used" / "settings.csv"))

    return {
        "run": manifest["run_name"],
        "finished": manifest["finished"],
        "scenario": manifest["scenario"],
        "versions": manifest["versions"],
        "wall_seconds": manifest["wall_seconds"],
        "plan_years": plan_years,
        "resolution_hours": int(config["time"]["resolution_hours"]),
        "discount_rate": config["costs"]["discount_rate"],
        "areas": areas,
        "domestic": domestic,
        "labels": labels,
        "colours": COLOURS,
        "order": TECHNOLOGY_ORDER,
        "findings": findings(tables, plan_years),
        "pdp": pdp_comparison(folder, tables, plan_years, domestic),
        "regions_input": records(regions),
        "system": records(tables["system"]),
        "capacity": records(tables["capacity"]),
        "generation": records(tables["generation"]),
        "hydro": records(tables["hydro"]),
        "links": records(tables["links"]),
        "regions": records(tables["regions"]),
        "monthly": records(tables["monthly"]),
        "cost_parts": records(tables["cost_parts"]),
        "plants": records(tables["plants"]),
        "vintages": records(tables["vintages"]) if not tables["vintages"].empty else [],
        "demand_summary": records(tables["demand_summary"]),
        "input_costs": records(tables["input_costs"]),
        "timings": records(tables["timings"]),
        "issues": records(inputs["issues"]) if "issues" in inputs else [],
        "settings": settings_rows,
        "inputs": shown_inputs,
        "hourly": hourly,
        "prices": prices,
        "files": data_files(folder, plan_years),
    }


def write_report(folder: str | Path) -> Path:
    """Write <folder>/report.html from the run's CSV files."""
    folder = Path(folder)
    if not (folder / "manifest.json").exists():
        raise FileNotFoundError(f"{folder} holds no finished run (no manifest.json)")
    data = report_data(folder)

    # "</" inside the JSON would end the script element early
    payload = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    title = f"PyPSA-KH results: {data['run']}"

    page = TEMPLATE.read_text(encoding="utf-8")
    page = page.replace("__TITLE__", html.escape(title))
    page = page.replace("__PLOTLY__", get_plotlyjs())
    page = page.replace("__DATA__", payload)

    path = folder / "report.html"
    path.write_text(page, encoding="utf-8")
    return path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m pypsa_kh.report results/<run name>")
    print(f"Wrote {write_report(sys.argv[1])}")
