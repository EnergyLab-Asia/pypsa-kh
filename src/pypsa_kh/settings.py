"""Settings: the default of every setting, and the checks on what a scenario sets.

A scenario's settings are in its settings.csv (or the workbook's `settings` sheet): one row per
setting, with a dotted key ("costs.discount_rate"), a value and a description. A value is written
as JSON, so a list is [2030, 2035, 2040] and a table is {"2030": 12.5}.

This file holds the default of every setting, so a misspelt key stops the run instead of being
silently ignored.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pandas as pd

# The repository root: this file is <root>/src/pypsa_kh/settings.py
ROOT = Path(__file__).resolve().parents[2]
SCENARIO_DATA = ROOT / "scenario_data"
RESULTS = ROOT / "results"

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
HOURS_PER_YEAR = 8760

# -------------------------------------------------------------------------------------------------
# Every setting: its default and what it means. The description is written into settings.csv and
# the workbook, so a user sees it next to the value.
# -------------------------------------------------------------------------------------------------
SETTINGS = [
    # (dotted key, default, description)
    ("plan_years", [2030, 2035, 2040],
     "The years the model plans, in order. Each needs its price columns in supply_points, "
     "default_costs and technology_costs (or the nearest earlier year's is used)."),
    ("time.resolution_hours", 1,
     "Hours per time step: 1, 2, 3, 4, 6 or 8. Coarser is faster and less exact."),
    ("costs.discount_rate", 0.08,
     "Real discount rate used to turn an investment into a cost per year (0.08 = 8%)."),
    ("costs.battery_hours", 4,
     "Hours of storage of a battery the model may build."),
    ("costs.unserved_energy", 1000.0,
     "Cost of demand that is not met, USD/MWh."),
    ("costs.co2_price", 0.0,
     "A price on CO2, USD per tonne, added to the running cost of plants and imports."),
    ("emissions.cap_mt", {},
     "An optional cap on the year's CO2 (imports included), MtCO2: {\"2030\": 12.5, \"2040\": 8}. "
     "Empty {}: no cap."),
    ("hydro.marginal_cost", 0.01,
     "Running cost of hydro, USD/MWh. A small value that breaks the tie with free solar."),
    ("planning.thermal_candidates", True,
     "FALSE: no dispatchable plant may grow, whatever its extendable tickbox says."),
    ("solver.method", "choose",
     "HiGHS method: choose (HiGHS decides), ipx (interior point), simplex, or hipo (needs highspy-extras)."),
    ("solver.crossover", False,
     "TRUE: an exact corner solution after an interior-point solve (slower)."),
    ("solver.threads", None,
     "Solver threads. Empty (null): every core of the computer."),
]

# Settings whose inner keys are free (years), so they are not checked key by key
FREE_KEYS = {"emissions.cap_mt"}


def nest(flat: dict) -> dict:
    """{"costs.discount_rate": 0.08} as {"costs": {"discount_rate": 0.08}}."""
    tree = {}
    for dotted_key, value in flat.items():
        parts = str(dotted_key).split(".")
        branch = tree
        for part in parts[:-1]:
            branch = branch.setdefault(part, {})
        branch[parts[-1]] = value
    return tree


def defaults_flat() -> dict:
    """Every setting's default as {dotted key: value}."""
    return {key: copy.deepcopy(default) for key, default, _ in SETTINGS}


def descriptions() -> dict:
    """What every setting means: {dotted key: description}."""
    return {key: description for key, _, description in SETTINGS}


# =================================================================================================
# Reading and writing the settings table
# =================================================================================================
def parse_value(text):
    """A cell of the settings table as a Python value.

    The cell is JSON where it can be read as JSON; TRUE/FALSE as Excel writes them are accepted;
    anything else is kept as text. An empty cell is None.
    """
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return None
    if isinstance(text, (bool, int, float)):
        # Excel hands back a whole number as a float: 1.0 means 1
        if isinstance(text, float) and text.is_integer():
            return int(text)
        return text
    stripped = str(text).strip()
    if stripped == "":
        return None
    if stripped.upper() in ("TRUE", "FALSE"):
        return stripped.upper() == "TRUE"
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return stripped


def settings_from_table(table: pd.DataFrame) -> dict:
    """The settings table (key, value, description) as {dotted key: value}."""
    flat = {}
    for _, row in table.iterrows():
        key = str(row["key"]).strip()
        if key == "" or key.lower() == "nan":
            continue
        flat[key] = parse_value(row["value"])
    return flat


def settings_table(flat: dict | None = None) -> pd.DataFrame:
    """The settings as a table with every setting, its value (JSON) and its description."""
    values = defaults_flat()
    values.update(flat or {})
    help_text = descriptions()
    rows = []
    for key, value in values.items():
        rows.append({"key": key, "value": json.dumps(value), "description": help_text.get(key, "")})
    return pd.DataFrame(rows, columns=["key", "value", "description"])


# =================================================================================================
# The checked configuration
# =================================================================================================
def make_config(flat: dict | None = None) -> dict:
    """A complete, checked configuration (nested) from the settings a scenario gives.

    An unknown key is an error; a setting the scenario leaves out takes its default.
    """
    values = defaults_flat()
    known = set(values)
    for key, value in (flat or {}).items():
        if key not in known:
            raise KeyError(f"Unknown setting '{key}'. The settings are: {', '.join(sorted(known))}")
        if value is None and key != "solver.threads":
            continue                                    # an empty cell keeps the default
        values[key] = value
    config = nest(values)

    # ---- plan years -------------------------------------------------------------------------------
    years = [int(year) for year in config["plan_years"]]
    if not years or years != sorted(set(years)):
        raise ValueError("plan_years must be in increasing order, without repeats")
    config["plan_years"] = years

    # ---- time ---------------------------------------------------------------------------------------
    if config["time"]["resolution_hours"] not in (1, 2, 3, 4, 6, 8):
        raise ValueError("time.resolution_hours must be 1, 2, 3, 4, 6 or 8")

    # ---- costs ------------------------------------------------------------------------------------
    if not 0 <= config["costs"]["discount_rate"] < 1:
        raise ValueError("costs.discount_rate must be a share between 0 and 1 (0.08 for 8%)")
    if config["costs"]["battery_hours"] <= 0:
        raise ValueError("costs.battery_hours must be above 0")

    # ---- emissions: JSON keeps the year keys as text ----------------------------------------------
    caps = config["emissions"]["cap_mt"] or {}
    config["emissions"]["cap_mt"] = {int(year): float(cap) for year, cap in caps.items()}

    # ---- solver -----------------------------------------------------------------------------------
    if config["solver"]["method"] not in ("choose", "ipx", "simplex", "hipo"):
        raise ValueError("solver.method must be choose, ipx, simplex or hipo")
    threads = config["solver"]["threads"]
    available = os.cpu_count() or 1
    if threads is None:
        threads = available
    if not isinstance(threads, int) or threads < 1:
        raise ValueError("solver.threads must be a whole number of at least 1, or empty")
    config["solver"]["threads"] = min(threads, available)

    return config
