"""Costs: what a plant costs to run, and what new capacity costs per year.

    table technology_costs      solar, onshore wind and batteries, per plan year (USD)
    table default_costs         each dispatchable carrier's fuel, O&M, investment, efficiency and CO2
    table dispatchable_plants   a plant's own value replaces its carrier's default

Annual cost of a new plant = overnight cost x (annuity(discount rate, lifetime) + fixed O&M share).
All money is USD of one year (no inflation); nothing is discounted between plan years.
"""
from __future__ import annotations

import pandas as pd

from .inputs import Inputs, as_switch
from .tables import DEFAULT_PARAMETERS


def annuity_factor(discount_rate: float, lifetime_years: float) -> float:
    """The share of an overnight cost paid each year to repay it over its lifetime."""
    if lifetime_years <= 0:
        raise ValueError("A lifetime must be above 0")
    if discount_rate == 0:
        return 1.0 / lifetime_years
    return discount_rate / (1.0 - (1.0 + discount_rate) ** -lifetime_years)


# =================================================================================================
# Dispatchable plants
# =================================================================================================
def default_value(default_costs: pd.DataFrame, carrier: str, parameter: str, year: int) -> float | None:
    """The carrier's default for a parameter in a plan year, or None when the table has none."""
    is_row = (default_costs["carrier"] == carrier) & (default_costs["parameter"] == parameter)
    rows = default_costs[is_row]
    column = f"value_{year}"
    if rows.empty or column not in rows.columns or pd.isna(rows[column].iloc[0]):
        return None
    return float(rows[column].iloc[0])


def plant_value(plant: pd.Series, default_costs: pd.DataFrame, parameter: str, year: int) -> tuple[float | None, str]:
    """A dispatchable plant's value for a parameter, and where it came from ("plant" or "default")."""
    own = plant.get(parameter)
    if pd.notna(own) and str(own).strip() != "":
        return float(own), "plant"
    found = default_value(default_costs, str(plant["carrier"]), parameter, year)
    if found is None:
        return None, "missing"
    return found, "default"


def resolve_dispatchable(plant: pd.Series, default_costs: pd.DataFrame, year: int, co2_price: float) -> dict:
    """Everything the network needs about one dispatchable plant in a plan year.

    marginal_cost (USD/MWh) = fuel / efficiency + VOM + CO2 price x tCO2 per MWh of fuel / efficiency.
    The investment values are needed only by a plant that can be extended.
    """
    values = {}
    sources = {}
    for parameter in DEFAULT_PARAMETERS:
        values[parameter], sources[parameter] = plant_value(plant, default_costs, parameter, year)

    needed = ["fuel_usd_per_mwh_th", "vom_usd_per_mwh", "efficiency", "tco2_per_mwh_th"]
    extendable = as_switch(plant.get("extendable"), f"dispatchable_plants: {plant['plant']}")
    if extendable:
        needed += ["fom_pct_per_year", "overnight_usd_per_kw", "lifetime_years"]
    missing = [name for name in needed if values[name] is None]
    if missing:
        raise ValueError(f"dispatchable_plants: {plant['plant']} has no {missing}, and its carrier "
                         f"'{plant['carrier']}' has no default for them in default_costs ({year})")

    efficiency = values["efficiency"]
    fuel_per_mwh = values["fuel_usd_per_mwh_th"] / efficiency
    co2_per_mwh = co2_price * values["tco2_per_mwh_th"] / efficiency
    values["marginal_cost"] = fuel_per_mwh + values["vom_usd_per_mwh"] + co2_per_mwh

    values["availability"] = 1.0
    if pd.notna(plant.get("availability")):
        values["availability"] = float(plant["availability"])
    values["min_stable_share"] = 0.0
    if pd.notna(plant.get("min_stable_share")):
        values["min_stable_share"] = float(plant["min_stable_share"])

    values["extendable"] = extendable
    values["sources"] = sources
    return values


def dispatchable_costs(inputs: Inputs, config: dict, plant: pd.Series, year: int) -> dict:
    """resolve_dispatchable, with capital_cost (USD per MW per year) for a plant that can be extended."""
    values = resolve_dispatchable(plant, inputs.default_costs, year, config["costs"]["co2_price"])
    values["capital_cost"] = 0.0
    if values["extendable"]:
        factor = annuity_factor(config["costs"]["discount_rate"], float(values["lifetime_years"]))
        fixed_om_share = float(values["fom_pct_per_year"]) / 100.0
        values["capital_cost"] = float(values["overnight_usd_per_kw"]) * 1000.0 * (factor + fixed_om_share)
    return values


# =================================================================================================
# Solar, wind and batteries
# =================================================================================================
def technology_value(inputs: Inputs, year: int, technology: str, parameter: str) -> float:
    """One value of the technology_costs table in a plan year."""
    costs = inputs.technology_costs
    rows = costs[(costs["technology"] == technology) & (costs["parameter"] == parameter)]
    if rows.empty:
        raise KeyError(f"technology_costs: there is no row for {technology} / {parameter}")
    value = rows[f"value_{year}"].iloc[0]
    if pd.isna(value):
        raise KeyError(f"technology_costs: {technology} / {parameter} has no value_{year}")
    return float(value)


def technology_costs(inputs: Inputs, config: dict, year: int) -> pd.DataFrame:
    """Solar, onshore wind and battery costs for one plan year, one row per carrier.

    capital_cost is USD per MW per year. A battery's is per MW of power with its hours of storage:
    the inverter is paid per kW and the cells per kWh.
    """
    rate = config["costs"]["discount_rate"]
    rows = {}

    # ---- solar and wind ---------------------------------------------------------------------------
    for carrier in ("solar", "onwind"):
        investment = technology_value(inputs, year, carrier, "investment")          # USD/kW
        lifetime = technology_value(inputs, year, carrier, "lifetime")
        fixed_om = technology_value(inputs, year, carrier, "FOM")                   # % a year
        variable_om = technology_value(inputs, year, carrier, "VOM")                # USD/MWh
        yearly_share = annuity_factor(rate, lifetime) + fixed_om / 100.0
        rows[carrier] = {
            "overnight_usd_per_kw": investment,
            "lifetime_years": lifetime,
            "fixed_om_pct": fixed_om,
            "capital_cost": investment * 1000.0 * yearly_share,
            "marginal_cost": variable_om,
            "round_trip_efficiency": float("nan"),
        }

    # ---- battery: inverter per kW, cells per kWh --------------------------------------------------
    hours = float(config["costs"]["battery_hours"])
    power = technology_value(inputs, year, "battery inverter", "investment")        # USD/kW
    power_life = technology_value(inputs, year, "battery inverter", "lifetime")
    power_om = technology_value(inputs, year, "battery inverter", "FOM")
    efficiency = technology_value(inputs, year, "battery inverter", "efficiency")
    energy = technology_value(inputs, year, "battery storage", "investment")        # USD/kWh
    energy_life = technology_value(inputs, year, "battery storage", "lifetime")
    energy_om = technology_value(inputs, year, "battery storage", "FOM")

    power_annual = power * 1000.0 * (annuity_factor(rate, power_life) + power_om / 100.0)
    energy_annual = energy * 1000.0 * (annuity_factor(rate, energy_life) + energy_om / 100.0)
    rows["battery"] = {
        "overnight_usd_per_kw": power + hours * energy,
        # the inverter's replacement is inside its own annuity, so the battery stands as long as its cells
        "lifetime_years": energy_life,
        "fixed_om_pct": power_om,
        "capital_cost": power_annual + hours * energy_annual,
        "marginal_cost": 0.0,
        "round_trip_efficiency": efficiency,
    }
    return pd.DataFrame(rows).T
