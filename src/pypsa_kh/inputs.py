"""Read, tidy, check and write the scenario inputs.

The inputs are a set of tables (tables.py). They come from one of two places:

    a scenario folder   <folder>/inputs/<table>.csv, one file per table, and <folder>/settings.csv
    an Excel workbook   one sheet per table, with the same names and columns

    read_scenario(folder)   ->  Inputs
    read_workbook(path)     ->  Inputs
    write_scenario(inputs, folder)

The model itself only ever reads a scenario folder: a workbook is first imported into one
(workbook.py), so that the CSV files are the record of what a run used.

Nothing is calculated here beyond tidying (types, TRUE/FALSE). A mistake in the inputs stops the
run here, with the table and the row named.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import settings
from .settings import HOURS_PER_YEAR
from .tables import (BY_NAME, DEFAULT_PARAMETERS, DISPATCHABLE_CARRIERS, HYDRO_KINDS, RENEWABLE_CARRIERS,
                     TABLES, TECHNOLOGY_PARAMETERS, Table)

TRUE_WORDS = ("TRUE", "1", "1.0", "YES", "Y")
FALSE_WORDS = ("FALSE", "0", "0.0", "NO", "N", "")


@dataclass
class Inputs:
    """The tables of one scenario, tidied, and its settings."""

    tables: dict = field(default_factory=dict)       # {table name: DataFrame}
    settings: dict = field(default_factory=dict)     # {dotted key: value}, as the scenario gives them
    source: Path | None = None                       # the folder or workbook they were read from

    def __getattr__(self, name: str) -> pd.DataFrame:
        """inputs.hydro_plants is inputs.tables["hydro_plants"]."""
        tables = self.__dict__.get("tables", {})
        if name in tables:
            return tables[name]
        if name in BY_NAME:
            raise AttributeError(f"The inputs have no '{name}' table")
        raise AttributeError(name)

    def has(self, name: str) -> bool:
        """Whether the scenario has a table, with at least one row."""
        return name in self.tables and not self.tables[name].empty

    def domestic_buses(self) -> list[str]:
        """The Cambodian nodes, in the order of the regions table."""
        regions = self.tables["regions"]
        return list(regions.loc[regions["domestic"], "bus"])

    def neighbour_buses(self) -> list[str]:
        """The neighbours' nodes."""
        regions = self.tables["regions"]
        return list(regions.loc[~regions["domestic"], "bus"])


# =================================================================================================
# Tidying
# =================================================================================================
def as_switch(value, where: str) -> bool:
    """A TRUE/FALSE cell as a bool; anything else is an error that names the cell."""
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return False
    text = str(value).strip().upper()
    if text in TRUE_WORDS:
        return True
    if text in FALSE_WORDS:
        return False
    raise ValueError(f"{where}: '{value}' is not TRUE or FALSE")


def tidy_table(table: Table, frame: pd.DataFrame) -> pd.DataFrame:
    """One table with clean headers, without empty rows, and with each column in its own type."""
    frame = frame.copy()
    frame.columns = [str(column).strip() for column in frame.columns]
    frame = frame.loc[:, [not column.startswith("Unnamed") for column in frame.columns]]
    frame = frame.dropna(how="all").reset_index(drop=True)

    # ---- wide tables: every column is a number ----------------------------------------------------
    if table.wide:
        for column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        return frame

    # ---- the described columns ----------------------------------------------------------------------
    for column in table.columns:
        if column.name not in frame.columns:
            continue
        values = frame[column.name]
        if column.kind in ("number", "year"):
            frame[column.name] = pd.to_numeric(values, errors="coerce")
        elif column.kind == "switch":
            cleaned = []
            for row_number, value in enumerate(values):
                cleaned.append(as_switch(value, f"{table.name}, row {row_number + 2}, column {column.name}"))
            frame[column.name] = np.array(cleaned, dtype=bool)
        else:
            # text and names: empty cells become "", and a number read as 2030.0 stays readable
            frame[column.name] = values.astype(object).where(values.notna(), "").astype(str).str.strip()

    # ---- the columns per plan year: numbers ---------------------------------------------------------
    if table.year_columns:
        prefix = f"{table.year_columns}_"
        for column in frame.columns:
            if column.startswith(prefix):
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame


def tidy(raw: dict, source: Path) -> Inputs:
    """Raw tables as read from disk -> Inputs. The settings table becomes the settings dict."""
    tables = {}
    for table in TABLES:
        if table.name not in raw:
            continue
        tables[table.name] = tidy_table(table, raw[table.name])

    given = {}
    if "settings" in tables:
        given = settings.settings_from_table(tables["settings"])
    return Inputs(tables=tables, settings=given, source=Path(source))


# =================================================================================================
# Reading
# =================================================================================================
def scenario_folder(folder: str | Path) -> Path:
    """A scenario folder, relative to the repository when it is not absolute."""
    path = Path(folder)
    if not path.is_absolute() and not path.exists():
        path = settings.ROOT / path
    if not (path / "inputs").is_dir():
        raise FileNotFoundError(f"{path} is not a scenario folder: it has no inputs/ folder")
    return path


def read_scenario(folder: str | Path) -> Inputs:
    """The inputs of a scenario folder: inputs/<table>.csv and settings.csv."""
    path = scenario_folder(folder)
    raw = {}
    for table in TABLES:
        if table.name == "settings":
            file = path / "settings.csv"
        else:
            file = path / "inputs" / f"{table.name}.csv"
        if file.exists():
            raw[table.name] = pd.read_csv(file, dtype=object if not table.wide else None, keep_default_na=True)
    return tidy(raw, path)


def read_workbook(path: str | Path) -> Inputs:
    """The inputs of an Excel workbook: one sheet per table. Sheets the model does not know are ignored."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"There is no workbook at {path}")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)             # openpyxl: data validation notices
        sheets = pd.read_excel(path, sheet_name=None, dtype=object)
    raw = {name: frame for name, frame in sheets.items() if name in BY_NAME}
    return tidy(raw, path)


def read_inputs(source: str | Path) -> Inputs:
    """Read a workbook (.xlsx) or a scenario folder, whichever the path is."""
    path = Path(source)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        return read_workbook(path)
    return read_scenario(path)


# =================================================================================================
# Writing
# =================================================================================================
def write_scenario(inputs: Inputs, folder: str | Path) -> Path:
    """Write the inputs as a scenario folder: settings.csv and inputs/<table>.csv."""
    folder = Path(folder)
    (folder / "inputs").mkdir(parents=True, exist_ok=True)

    # every setting is written, the scenario's own value or the default, with its description
    settings.settings_table(inputs.settings).to_csv(folder / "settings.csv", index=False)

    for name, frame in inputs.tables.items():
        if name == "settings":
            continue
        frame.to_csv(folder / "inputs" / f"{name}.csv", index=False)
    return folder


# =================================================================================================
# Plan-year columns
# =================================================================================================
def fill_year_columns(inputs: Inputs, plan_years: list[int]) -> list[str]:
    """Give every plan year its price_/value_ column: a missing one takes the nearest earlier year's.

    (The first plan year takes the nearest later one when nothing is earlier.) Changes the inputs in
    place and returns a note for each column it made.
    """
    notes = []
    for table in TABLES:
        if not table.year_columns or table.name not in inputs.tables:
            continue
        frame = inputs.tables[table.name]
        prefix = f"{table.year_columns}_"
        held = sorted(int(column[len(prefix):]) for column in frame.columns if column.startswith(prefix))
        if not held:
            continue
        for year in plan_years:
            if year in held:
                continue
            earlier = [other for other in held if other < year]
            taken_from = max(earlier) if earlier else min(held)
            frame[f"{prefix}{year}"] = frame[f"{prefix}{taken_from}"]
            notes.append(f"{table.name}: {prefix}{year} was missing and takes {prefix}{taken_from}")
    return notes


# =================================================================================================
# In service
# =================================================================================================
def in_service(row: pd.Series, year: int) -> bool:
    """Commissioned at the start of commissioning_year, decommissioned at the end of decommissioning_year."""
    starts = row.get("commissioning_year")
    ends = row.get("decommissioning_year")
    if pd.notna(starts) and float(starts) > year:
        return False
    if pd.notna(ends) and float(ends) < year:
        return False
    return True


def in_service_rows(frame: pd.DataFrame, year: int) -> pd.DataFrame:
    """The active rows of a plant table that are in service in a plan year."""
    if frame.empty:
        return frame
    keep = []
    for _, row in frame.iterrows():
        keep.append(bool(row["active"]) and in_service(row, year))
    return frame[np.array(keep, dtype=bool)]


def links_in_service(inputs: Inputs, year: int) -> pd.DataFrame:
    """The active one-way links in service in a plan year."""
    lines = inputs.interconnections
    keep = lines["active"] & (lines["from_year"].fillna(0) <= year)
    if "to_year" in lines.columns:
        keep = keep & (lines["to_year"].fillna(9999) >= year)
    return lines[keep]


# =================================================================================================
# Checks
# =================================================================================================
def column_problems(inputs: Inputs, plan_years: list[int]) -> list[str]:
    """Missing tables, missing columns and empty names."""
    problems = []
    for table in TABLES:
        if table.name not in inputs.tables:
            if not table.optional and table.name != "settings":
                problems.append(f"The table '{table.name}' is missing")
            continue
        frame = inputs.tables[table.name]
        for column in table.columns:
            if "<year>" in column.name:
                for year in plan_years:
                    name = column.name.replace("<year>", str(year))
                    if name not in frame.columns:
                        problems.append(f"{table.name}: the column {name} is missing")
                continue
            if column.name not in frame.columns:
                if column.required:
                    problems.append(f"{table.name}: the column '{column.name}' is missing")
                continue
            if column.kind == "name":
                empty = frame[column.name].astype(str).str.strip() == ""
                for row_number in frame.index[empty]:
                    problems.append(f"{table.name}, row {row_number + 2}: '{column.name}' is empty")
    return problems


def series_problems(inputs: Inputs) -> list[str]:
    """The hourly and monthly tables: the number of rows, gaps and ranges."""
    problems = []
    expected_rows = {"demand_curves": HOURS_PER_YEAR, "renewable_profiles": HOURS_PER_YEAR, "hydro_monthly": 12}
    index_column = {"demand_curves": "hour", "renewable_profiles": "hour", "hydro_monthly": "month"}

    for name, rows in expected_rows.items():
        if name not in inputs.tables:
            continue
        frame = inputs.tables[name]
        if len(frame) != rows:
            problems.append(f"{name}: {len(frame):,} rows, but it needs {rows:,}")
            continue
        for column in frame.columns:
            if column == index_column[name]:
                continue
            values = frame[column]
            if values.isna().any():
                problems.append(f"{name}: column '{column}' has {int(values.isna().sum())} empty or non-numeric cells")
            elif (values < 0).any():
                problems.append(f"{name}: column '{column}' has negative values")
            elif name == "renewable_profiles" and (values > 1.0 + 1e-9).any():
                problems.append(f"{name}: column '{column}' goes above 1 (it is output per MW installed)")
            elif name == "hydro_monthly" and abs(float(values.sum()) - 1.0) > 0.005:
                problems.append(f"{name}: column '{column}' adds to {values.sum():.3f}, not 1")
    return problems


def unique_problems(frame: pd.DataFrame, table: str, column: str) -> list[str]:
    """Names used twice in a column that must be unique."""
    repeated = frame[column][frame[column].duplicated()]
    return [f"{table}: '{name}' appears more than once in {column}" for name in sorted(set(repeated))]


def reference_problems(inputs: Inputs) -> list[str]:
    """Rows that point at something that is not there: a bus, a curve, a profile, a carrier."""
    problems = []
    domestic = set(inputs.domestic_buses())
    every_bus = set(inputs.regions["bus"])
    problems += unique_problems(inputs.regions, "regions", "bus")
    if not domestic:
        problems.append("regions: no node has domestic TRUE")

    # ---- plants sit on Cambodian nodes ----------------------------------------------------------------
    for name in ("hydro_plants", "dispatchable_plants", "renewable_plants", "storage_plants"):
        if name not in inputs.tables:
            continue
        frame = inputs.tables[name]
        problems += unique_problems(frame, name, "plant")
        for _, plant in frame.iterrows():
            if plant["bus"] not in domestic:
                problems.append(f"{name}: {plant['plant']} is on '{plant['bus']}', which is not a Cambodian node")
            if plant["active"] and not plant["p_nom_mw"] >= 0:
                problems.append(f"{name}: {plant['plant']} has no p_nom_mw")

    # ---- demand ---------------------------------------------------------------------------------------
    curves = set(inputs.demand_curves.columns) - {"hour"}
    for _, demand in inputs.demands.iterrows():
        if demand["bus"] not in every_bus:
            problems.append(f"demands: {demand['name']} is on '{demand['bus']}', which is not in regions")
        if demand["curve"] not in curves:
            problems.append(f"demands: {demand['name']} uses the curve '{demand['curve']}', "
                            "which is not a column of demand_curves")
        for rate in ("energy_growth_pct", "peak_growth_pct", "min_growth_pct"):
            if pd.isna(demand[rate]) or demand[rate] <= -100:
                problems.append(f"demands: {demand['name']} needs a {rate} above -100")
    active_demand = inputs.demands[inputs.demands["active"]]
    for bus in sorted(domestic - set(active_demand["bus"])):
        problems.append(f"demands: the Cambodian node {bus} has no active demand")
    if inputs.has("demand_targets"):
        names = set(inputs.demands["name"])
        for _, target in inputs.demand_targets.iterrows():
            if target["name"] not in names:
                problems.append(f"demand_targets: '{target['name']}' is not a row of demands")
            if pd.isna(target["energy_gwh"]) or pd.isna(target["peak_mw"]):
                problems.append(f"demand_targets: {target['name']} {target['year']} needs energy_gwh and peak_mw")

    # ---- hydro ----------------------------------------------------------------------------------------
    monthly = set(inputs.hydro_monthly.columns) - {"month"}
    for _, plant in inputs.hydro_plants.iterrows():
        if plant["kind"] not in HYDRO_KINDS:
            problems.append(f"hydro_plants: {plant['plant']} has kind '{plant['kind']}'; use one of {HYDRO_KINDS}")
        if plant["monthly_profile"] not in monthly:
            problems.append(f"hydro_plants: {plant['plant']} uses the monthly profile '{plant['monthly_profile']}', "
                            "which is not a column of hydro_monthly")
        if plant["active"] and not plant["annual_gwh"] >= 0:
            problems.append(f"hydro_plants: {plant['plant']} has no annual_gwh")

    # ---- dispatchable ---------------------------------------------------------------------------------
    for _, plant in inputs.dispatchable_plants.iterrows():
        if plant["carrier"] not in DISPATCHABLE_CARRIERS:
            problems.append(f"dispatchable_plants: {plant['plant']} has carrier '{plant['carrier']}'; "
                            f"use one of {sorted(DISPATCHABLE_CARRIERS)}")

    # ---- renewables and candidates ----------------------------------------------------------------------
    profiles = set(inputs.renewable_profiles.columns) - {"hour"}
    for _, plant in inputs.renewable_plants.iterrows():
        if plant["carrier"] not in RENEWABLE_CARRIERS:
            problems.append(f"renewable_plants: {plant['plant']} has carrier '{plant['carrier']}'; use solar or onwind")
        if plant["profile"] not in profiles:
            problems.append(f"renewable_plants: {plant['plant']} uses the profile '{plant['profile']}', "
                            "which is not a column of renewable_profiles")

    problems += unique_problems(inputs.candidates, "candidates", "candidate")
    for _, candidate in inputs.candidates.iterrows():
        if candidate["bus"] not in domestic:
            problems.append(f"candidates: {candidate['candidate']} is on '{candidate['bus']}', not a Cambodian node")
        if candidate["carrier"] not in (*RENEWABLE_CARRIERS, "battery"):
            problems.append(f"candidates: {candidate['candidate']} has carrier '{candidate['carrier']}'; "
                            "use solar, onwind or battery")
        elif candidate["carrier"] != "battery" and candidate["profile"] not in profiles:
            problems.append(f"candidates: {candidate['candidate']} uses the profile '{candidate['profile']}', "
                            "which is not a column of renewable_profiles")

    # ---- interconnections and supply points -------------------------------------------------------------
    lines = inputs.interconnections
    problems += unique_problems(lines, "interconnections", "link")
    for _, line in lines.iterrows():
        for end in ("bus0", "bus1"):
            if line[end] not in every_bus:
                problems.append(f"interconnections: {line['link']} has {end} '{line[end]}', which is not in regions")
        if line["bus0"] == line["bus1"]:
            problems.append(f"interconnections: {line['link']} starts and ends at the same node")
        if line["active"] and not line["p_nom_mw"] >= 0:
            problems.append(f"interconnections: {line['link']} has no p_nom_mw")
        if line["active"] and not 0 < line["efficiency"] <= 1:
            problems.append(f"interconnections: {line['link']} needs an efficiency above 0 and at most 1")
    for connection, rows in lines[lines["active"]].groupby("connection"):
        if len(rows) > 2:
            problems.append(f"interconnections: the connection '{connection}' has {len(rows)} active links; "
                            "a connection has at most two, one in each direction")

    neighbours = set(inputs.neighbour_buses())
    for _, point in inputs.supply_points.iterrows():
        if point["bus"] not in neighbours:
            problems.append(f"supply_points: '{point['bus']}' is not a neighbour node of regions (domestic FALSE)")
    return problems


def cost_problems(inputs: Inputs, plan_years: list[int]) -> list[str]:
    """Costs that a plant or a candidate needs and the tables do not hold."""
    from .costs import resolve_dispatchable            # costs imports this module

    problems = []

    # ---- every dispatchable plant resolves in every plan year it is in service -----------------------
    for year in plan_years:
        for _, plant in in_service_rows(inputs.dispatchable_plants, year).iterrows():
            try:
                resolve_dispatchable(plant, inputs.default_costs, year, co2_price=0.0)
            except ValueError as error:
                problems.append(str(error))

    # ---- the candidates' technologies have every parameter ------------------------------------------
    costs = inputs.technology_costs
    held = set(zip(costs["technology"], costs["parameter"]))
    for technology, parameter in TECHNOLOGY_PARAMETERS:
        if (technology, parameter) not in held:
            problems.append(f"technology_costs: there is no row for {technology} / {parameter}")
            continue
        row = costs[(costs["technology"] == technology) & (costs["parameter"] == parameter)].iloc[0]
        for year in plan_years:
            if f"value_{year}" in costs.columns and pd.isna(row[f"value_{year}"]):
                problems.append(f"technology_costs: {technology} / {parameter} has no value_{year}")

    # ---- supply points have a price in every plan year ----------------------------------------------
    points = inputs.supply_points
    for _, point in points[points["active"]].iterrows():
        for year in plan_years:
            if f"price_{year}" in points.columns and pd.isna(point[f"price_{year}"]):
                problems.append(f"supply_points: {point['bus']} has no price_{year}")
    return problems


def check_inputs(inputs: Inputs, config: dict) -> list[str]:
    """Check the inputs against the configuration. Stops with every problem listed; returns notes.

    The notes say what was filled in (a plan year without its own price column).
    """
    plan_years = config["plan_years"]
    notes = fill_year_columns(inputs, plan_years)

    problems = column_problems(inputs, plan_years)
    if not problems:
        # the later checks read columns, so they run only once every column is there
        problems += series_problems(inputs)
        problems += reference_problems(inputs)
    if not problems:
        problems += cost_problems(inputs, plan_years)

    if problems:
        listed = "\n".join(f"  - {problem}" for problem in problems)
        raise ValueError(f"The inputs of {inputs.source} have {len(problems)} problem(s):\n{listed}")
    return notes
