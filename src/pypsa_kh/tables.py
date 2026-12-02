"""The input tables: what each one is for, its columns, and what every column means.

This is the single description of the inputs. It is used to

    check a scenario      a missing column stops the run with the table and column named
    write the workbook    every header cell carries its column's meaning as a comment, and the
                          `columns` sheet lists them all
    tidy what is read     TRUE/FALSE, numbers and text are brought to one type each

A table is one CSV file in a scenario's inputs/ folder (<table>.csv) and one sheet of the Excel
workbook, with the same name and the same columns.

Column kinds
------------
    text     kept as text; an empty cell is ""
    name     text that must be filled in
    switch   TRUE or FALSE
    number   a number; an empty cell is "not given" (NaN)
    year     a whole year; an empty cell is "no limit"

Tables with a column per plan year (supply_points, default_costs, technology_costs) hold columns
named price_<year> or value_<year>; they are described here as price_<year> and value_<year>.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Column:
    """One column of an input table."""

    name: str
    kind: str                # text, name, switch, number or year
    meaning: str
    required: bool = True    # False: the column may be left out of the table altogether


@dataclass(frozen=True)
class Table:
    """One input table."""

    name: str
    purpose: str
    columns: tuple
    wide: bool = False              # True: an hourly or monthly table whose other columns are free series
    year_columns: str = ""          # "price" or "value": the table has a column per plan year
    optional: bool = False          # True: a scenario may leave the table out


# The carriers a dispatchable plant may have, and the technology each is reported as
DISPATCHABLE_CARRIERS = {"coal": "Coal", "lignite": "Coal", "gas": "Gas", "lng": "Gas", "oil": "Oil",
                         "hfo": "Oil", "diesel": "Oil", "biomass": "Biomass"}
RENEWABLE_CARRIERS = ("solar", "onwind")
HYDRO_KINDS = ("reservoir", "run_of_river")

# A dispatchable plant's parameters that take the carrier's default when the plant's cell is empty
DEFAULT_PARAMETERS = {
    "fuel_usd_per_mwh_th": "USD per MWh of fuel (thermal)",
    "vom_usd_per_mwh": "USD per MWh of electricity",
    "fom_pct_per_year": "% of the overnight cost per year",
    "overnight_usd_per_kw": "USD/kW",
    "lifetime_years": "years",
    "efficiency": "MWh of electricity per MWh of fuel",
    "tco2_per_mwh_th": "t CO2 per MWh of fuel",
}

# The rows technology_costs must have: (technology, parameter)
TECHNOLOGY_PARAMETERS = [
    ("solar", "investment"), ("solar", "FOM"), ("solar", "VOM"), ("solar", "lifetime"),
    ("onwind", "investment"), ("onwind", "FOM"), ("onwind", "VOM"), ("onwind", "lifetime"),
    ("battery inverter", "investment"), ("battery inverter", "FOM"), ("battery inverter", "lifetime"),
    ("battery inverter", "efficiency"),
    ("battery storage", "investment"), ("battery storage", "FOM"), ("battery storage", "lifetime"),
]


# -------------------------------------------------------------------------------------------------
# Columns shared by the plant tables
# -------------------------------------------------------------------------------------------------
def plant_columns_start(bus_text: str) -> list[Column]:
    """The first columns of every plant table: who, whether, what and where."""
    return [
        Column("plant", "name", "The plant's name; unique within its table."),
        Column("active", "switch", "TRUE: the plant is in the model (in the years it is in service). FALSE: listed only."),
        Column("status", "text", "operating, under construction, committed, planned or candidate. Information, "
                                 "except that 'operating' renewable plants are reported as existing."),
        Column("bus", "name", bus_text),
        Column("latitude", "number", "Degrees north (WGS84). Information: used for maps only."),
        Column("longitude", "number", "Degrees east (WGS84). Information: used for maps only."),
    ]


SERVICE_YEARS = [
    Column("commissioning_year", "year", "In service from the START of this year. Empty: already operating."),
    Column("decommissioning_year", "year", "In service to the END of this year. Empty: it stays to the end of the plan."),
]
NOTES = [
    Column("note", "text", "Why the row is as it is; say here when a value is an assumption."),
    Column("source", "text", "Where the row comes from."),
]
DOMESTIC_BUS = "The Cambodian node the plant feeds (KH: the whole country is one node)."


# -------------------------------------------------------------------------------------------------
# The tables, in the order the workbook shows them
# -------------------------------------------------------------------------------------------------
TABLES = [
    Table(
        "settings",
        "The run's settings: plan years, time step, discount rate, solver. One row per setting.",
        (
            Column("key", "name", "The setting's name (do not change)."),
            Column("value", "text", "The value. A list is written [2030, 2035, 2040]; TRUE/FALSE for a switch."),
            Column("description", "text", "What the setting does."),
        ),
    ),
    Table(
        "regions",
        "The nodes (buses) of the model: Cambodia (one node) and the neighbours it imports from.",
        (
            Column("bus", "name", "The node's short name, used in every other table."),
            Column("domestic", "switch", "TRUE: a Cambodian node (its demand, plants and costs are Cambodia's). "
                                         "FALSE: a neighbour, a source of imports."),
            Column("country", "text", "Two-letter country code."),
            Column("label", "text", "The name shown in the report."),
            Column("longitude", "number", "Where the node is drawn on the map, degrees east."),
            Column("latitude", "number", "Where the node is drawn on the map, degrees north."),
            Column("note", "text", "What the node covers.", required=False),
        ),
    ),
    Table(
        "provinces",
        "Which province belongs to which node. Information: it documents the east/west split and is "
        "what the demand split and the plant allocation were made from. The model does not read it.",
        (
            Column("province", "name", "The province."),
            Column("bus", "name", "The node it belongs to."),
            Column("population", "number", "Population (information).", required=False),
            Column("note", "text", "Notes.", required=False),
        ),
        optional=True,
    ),
    Table(
        "demands",
        "The demand of each node: an hourly curve of a base year, grown to each plan year.",
        (
            Column("name", "name", "A name for the row."),
            Column("active", "switch", "TRUE: the demand is in the model."),
            Column("bus", "name", "The node the demand is on."),
            Column("curve", "name", "The column of demand_curves that holds its 8,760 hourly MW."),
            Column("base_year", "year", "The year the curve stands for."),
            Column("energy_growth_pct", "number", "Growth of annual energy from the base year, % a year."),
            Column("peak_growth_pct", "number", "Growth of the peak (highest hour), % a year."),
            Column("min_growth_pct", "number", "Growth of the minimum (lowest hour), % a year."),
            Column("note", "text", "Where the curve and the rates come from.", required=False),
        ),
    ),
    Table(
        "demand_curves",
        "Hourly demand of the base year, MW: 8,760 rows (no 29 February), one column per curve.",
        (
            Column("hour", "number", "Hour of the year, 0 to 8759 (0 = 1 January 00:00, local time)."),
        ),
        wide=True,
    ),
    Table(
        "demand_targets",
        "Optional: the energy and peak a demand must have in a given year. Where a plan year is listed, the "
        "curve is reshaped to meet them exactly, and the growth rates of the demands table are not used for it.",
        (
            Column("name", "name", "The demands row the target is for."),
            Column("year", "year", "The plan year."),
            Column("energy_gwh", "number", "Annual energy, GWh."),
            Column("peak_mw", "number", "Peak (highest hour), MW."),
            Column("min_mw", "number", "Lowest hour, MW. Empty: the base curve's lowest hour, scaled with the peak.",
                   required=False),
            Column("note", "text", "Where the figures come from.", required=False),
        ),
        optional=True,
    ),
    Table(
        "hydro_plants",
        "Every hydro plant. Its energy is annual_gwh, spread over the months by its monthly profile.",
        tuple(
            plant_columns_start(DOMESTIC_BUS)
            + [
                Column("p_nom_mw", "number", "Installed capacity, MW."),
                *SERVICE_YEARS,
                Column("annual_gwh", "number", "Energy in an average year, GWh."),
                Column("kind", "name", "reservoir: the month's energy may be used in any hour of the month. "
                                       "run_of_river: output in every hour is limited to the month's average flow."),
                Column("monthly_profile", "name", "The column of hydro_monthly that spreads annual_gwh over the months."),
                *NOTES,
            ]
        ),
    ),
    Table(
        "hydro_monthly",
        "Share of a hydro plant's annual energy in each month (each column adds to 1): 12 rows.",
        (
            Column("month", "number", "Month, 1 (January) to 12 (December)."),
        ),
        wide=True,
    ),
    Table(
        "dispatchable_plants",
        "Coal, gas, oil and biomass plants: those standing, those committed, and those the model may build.",
        tuple(
            plant_columns_start(DOMESTIC_BUS)[:2]
            + [Column("carrier", "name", "coal, lignite, gas, lng, oil, hfo, diesel or biomass: the rows of "
                                         "default_costs an empty cell takes.")]
            + plant_columns_start(DOMESTIC_BUS)[2:]
            + [
                Column("p_nom_mw", "number", "MW standing (its capital is sunk and not counted). 0 for a pure candidate."),
                Column("extendable", "switch", "TRUE: the model may build more, from the commissioning year, "
                                               "up to p_nom_max_mw, at the capital cost."),
                Column("p_nom_min_mw", "number", "Extendable: the least MW the plant must have. Empty: 0."),
                Column("p_nom_max_mw", "number", "Extendable: the most MW the plant may have (p_nom_mw included). Empty: no limit."),
                *SERVICE_YEARS,
                Column("efficiency", "number", "MWh of electricity per MWh of fuel. Empty: the carrier's default."),
                Column("tco2_per_mwh_th", "number", "t CO2 per MWh of fuel. Empty: the carrier's default."),
                Column("availability", "number", "Share of capacity available in every hour, 0 to 1. Empty: 1."),
                Column("min_stable_share", "number", "Least output as a share of available capacity (must-run). Empty: 0."),
                Column("annual_limit_gwh", "number", "Most GWh a year (a fuel or contract limit). Empty: no limit."),
                Column("fuel_usd_per_mwh_th", "number", "Fuel, USD per MWh of fuel. Empty: the carrier's default."),
                Column("vom_usd_per_mwh", "number", "Variable O&M, USD per MWh of electricity. Empty: the carrier's default."),
                Column("fom_pct_per_year", "number", "Fixed O&M, % of the overnight cost a year. Empty: the carrier's default."),
                Column("overnight_usd_per_kw", "number", "Overnight investment, USD/kW. Empty: the carrier's default."),
                Column("lifetime_years", "number", "Economic lifetime, years. Empty: the carrier's default."),
                *NOTES,
            ]
        ),
    ),
    Table(
        "renewable_plants",
        "Solar and wind plants that stand or are committed (not the model's choice), each with an hourly profile.",
        tuple(
            plant_columns_start(DOMESTIC_BUS)[:2]
            + [Column("carrier", "name", "solar or onwind.")]
            + plant_columns_start(DOMESTIC_BUS)[2:]
            + [
                Column("p_nom_mw", "number", "Installed capacity, MW (AC)."),
                *SERVICE_YEARS,
                Column("profile", "name", "The column of renewable_profiles the plant follows."),
                *NOTES,
            ]
        ),
    ),
    Table(
        "storage_plants",
        "Batteries that stand or are committed (not the model's choice).",
        tuple(
            plant_columns_start(DOMESTIC_BUS)[:2]
            + [Column("carrier", "name", "battery.")]
            + plant_columns_start(DOMESTIC_BUS)[2:]
            + [
                Column("p_nom_mw", "number", "Power, MW."),
                Column("storage_hours", "number", "Hours of full output the store holds. Empty: the setting costs.battery_hours."),
                Column("round_trip_efficiency", "number", "Round-trip efficiency, 0 to 1. Empty: the battery inverter's "
                                                          "efficiency in technology_costs."),
                *SERVICE_YEARS,
                *NOTES,
            ]
        ),
        optional=True,
    ),
    Table(
        "candidates",
        "What the model may build besides the extendable dispatchable plants: solar, wind and batteries per node.",
        (
            Column("candidate", "name", "The candidate's name; unique."),
            Column("active", "switch", "TRUE: the model may build it."),
            Column("bus", "name", "The Cambodian node it would be built at."),
            Column("carrier", "name", "solar, onwind or battery."),
            Column("profile", "text", "Solar and wind: the column of renewable_profiles it follows. Empty for a battery."),
            Column("p_nom_min_mw", "number", "The least MW that must stand (built in all years together). Empty: 0."),
            Column("p_nom_max_mw", "number", "The most MW that may stand: the resource potential. Empty: no limit."),
            Column("note", "text", "Where the potential comes from.", required=False),
        ),
    ),
    Table(
        "interconnections",
        "Transmission between the nodes. Each row is a ONE-WAY link, so a connection has two rows, one in each direction.",
        (
            Column("link", "name", "The link's name; unique. By habit: FROM->TO."),
            Column("connection", "name", "The connection both directions belong to (the same text on both rows)."),
            Column("active", "switch", "TRUE: the link is in the model from from_year."),
            Column("bus0", "name", "The node power leaves."),
            Column("bus1", "name", "The node power arrives at."),
            Column("p_nom_mw", "number", "Most MW the link can carry."),
            Column("marginal_cost_usd_per_mwh", "number", "A price per MWh sent (a wheeling charge, or a small value that stops loops)."),
            Column("efficiency", "number", "Share of what is sent that arrives (1 = no losses)."),
            Column("from_year", "year", "In service from this year. Empty: already in service."),
            Column("to_year", "year", "In service to the end of this year. Empty: no end.", required=False),
            Column("note", "text", "Voltage, circuits, where the MW comes from.", required=False),
        ),
    ),
    Table(
        "supply_points",
        "Imports: what each neighbour can supply, and at what price in each plan year.",
        (
            Column("bus", "name", "The neighbour's node (a row of regions with domestic FALSE)."),
            Column("active", "switch", "TRUE: the neighbour can supply."),
            Column("p_nom_mw", "number", "Most MW the neighbour can supply (the links limit it too)."),
            Column("price_<year>", "number", "Price of the import in that plan year, USD/MWh."),
            Column("tco2_per_mwh", "number", "CO2 of the imported power, t per MWh."),
            Column("annual_limit_gwh", "number", "Most GWh a year (a contract limit). Empty: no limit.", required=False),
            Column("note", "text", "Where the price comes from.", required=False),
        ),
        year_columns="price",
    ),
    Table(
        "default_costs",
        "Costs and physics of each dispatchable carrier, per plan year: what a plant's empty cell takes.",
        (
            Column("carrier", "name", "The carrier of the dispatchable plants these values serve."),
            Column("parameter", "name", "fuel_usd_per_mwh_th, vom_usd_per_mwh, fom_pct_per_year, overnight_usd_per_kw, "
                                        "lifetime_years, efficiency or tco2_per_mwh_th."),
            Column("unit", "text", "The unit of the values."),
            Column("value_<year>", "number", "The value in that plan year."),
            Column("source", "text", "Where the value comes from.", required=False),
        ),
        year_columns="value",
    ),
    Table(
        "technology_costs",
        "Costs of what the candidates table offers (solar, onshore wind, batteries), per plan year, in USD.",
        (
            Column("technology", "name", "solar, onwind, battery inverter (per kW of power) or battery storage (per kWh)."),
            Column("parameter", "name", "investment, FOM (% of investment a year), VOM (USD/MWh), lifetime (years) "
                                        "or efficiency (round trip, battery inverter)."),
            Column("unit", "text", "The unit of the values."),
            Column("value_<year>", "number", "The value in that plan year."),
            Column("source", "text", "Where the value comes from.", required=False),
        ),
        year_columns="value",
    ),
    Table(
        "renewable_profiles",
        "Hourly output of solar and wind per MW installed (0 to 1): 8,760 rows, one column per profile.",
        (
            Column("hour", "number", "Hour of the year, 0 to 8759 (0 = 1 January 00:00, local time)."),
        ),
        wide=True,
    ),
    Table(
        "issues",
        "Open questions and assumptions a reader of the results should know about. Shown in the report.",
        (
            Column("area", "text", "demand, hydro, thermal, renewables, imports, costs ..."),
            Column("issue", "text", "The issue."),
        ),
        optional=True,
    ),
]

BY_NAME = {table.name: table for table in TABLES}
TABLE_NAMES = [table.name for table in TABLES]
PLANT_TABLES = ["hydro_plants", "dispatchable_plants", "renewable_plants", "storage_plants"]


def year_column(table: Table, year: int) -> str:
    """The name of a table's column for a plan year: price_2030 or value_2030."""
    return f"{table.year_columns}_{int(year)}"


def column_help_table() -> pd.DataFrame:
    """Every table and column with what it means: the workbook's `columns` sheet."""
    rows = []
    for table in TABLES:
        for column in table.columns:
            rows.append({
                "sheet": table.name,
                "column": column.name,
                "kind": column.kind,
                "required": "yes" if column.required else "optional",
                "what it means": column.meaning,
            })
        if table.wide:
            rows.append({
                "sheet": table.name,
                "column": "(every other column)",
                "kind": "number",
                "required": "yes",
                "what it means": "One series; its header is the name other tables refer to.",
            })
    return pd.DataFrame(rows)
