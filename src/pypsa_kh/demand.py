"""Demand: an hourly curve of a base year per node, grown to each plan year.

A demand curve is 8,760 hourly values in MW for a base year (a column of the demand_curves table),
allocated to one node by a row of the demands table. For a plan year its annual energy, its peak
and its minimum are grown from the base year at three rates (percent a year), and the curve is
reshaped to meet all three. The demand of a node is the sum of its curves.

Where the optional demand_targets table gives a plan year's energy and peak for a demand (a forecast
published year by year), the curve is reshaped to meet those instead of the growth rates.

Why three rates: in a growing system the peak usually grows faster than the energy (air
conditioning), and scaling by one factor cannot show that.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .inputs import Inputs
from .settings import HOURS_PER_YEAR


def hours_of_year(year: int) -> pd.DatetimeIndex:
    """The 8,760 hours of a year, 29 February left out."""
    hours = pd.date_range(f"{year}-01-01", f"{year}-12-31 23:00", freq="h")
    is_leap_day = (hours.month == 2) & (hours.day == 29)
    return hours[~is_leap_day]


def facts(values: np.ndarray) -> dict:
    """Annual energy, peak, minimum and load factor of a curve."""
    return {
        "energy_gwh": float(values.sum()) / 1000.0,
        "peak_mw": float(values.max()),
        "min_mw": float(values.min()),
        "load_factor": float(values.mean() / values.max()),
    }


# =================================================================================================
# Stretching a curve to an energy, a peak and a minimum
# =================================================================================================
def position_in_range(shape) -> np.ndarray:
    """Each hour's place between the shape's minimum (0) and maximum (1)."""
    values = np.asarray(shape, dtype=float)
    if len(values) == 0 or np.isnan(values).any():
        raise ValueError("stretch_profile: the shape is empty or has gaps")
    if np.ptp(values) == 0:
        raise ValueError("stretch_profile: the shape is flat, so it has no peak or low to stretch")
    return (values - values.min()) / np.ptp(values)


def stretch_gamma(shape, energy_gwh: float, p_max_mw: float, p_min_mw: float) -> float:
    """The power of stretch_profile that gives the energy.

    The mean of u ** gamma falls steadily as gamma grows, so a bisection finds it. gamma > 1 makes
    the peaks narrower than the shape's (a lower load factor), gamma < 1 makes them broader.
    """
    position = position_in_range(shape)
    if not 0 <= p_min_mw < p_max_mw:
        raise ValueError(f"stretch_profile: need 0 <= p_min < p_max, not {p_min_mw} and {p_max_mw}")
    mean_mw = energy_gwh * 1000.0 / len(position)
    if not p_min_mw < mean_mw < p_max_mw:
        raise ValueError(
            f"stretch_profile: {energy_gwh:,.0f} GWh over {len(position)} hours is a mean of "
            f"{mean_mw:,.0f} MW, which must lie between p_min ({p_min_mw:,.0f}) and p_max ({p_max_mw:,.0f})"
        )
    wanted = (mean_mw - p_min_mw) / (p_max_mw - p_min_mw)

    def mean_at(log_gamma: float) -> float:
        return float(np.mean(position ** np.exp(log_gamma)))

    # Bisection on log(gamma), between 1/1000 and 1000
    low = np.log(1e-3)
    high = np.log(1e3)
    if not mean_at(high) < wanted < mean_at(low):
        raise ValueError(
            f"stretch_profile: a mean of {mean_mw:,.0f} MW between {p_min_mw:,.0f} and {p_max_mw:,.0f} MW "
            "is too close to one of them to reach from this shape"
        )
    for _ in range(100):
        middle = (low + high) / 2.0
        if mean_at(middle) > wanted:
            low = middle
        else:
            high = middle
    return float(np.exp((low + high) / 2.0))


def stretch_profile(shape, energy_gwh: float, p_max_mw: float, p_min_mw: float) -> np.ndarray:
    """A profile stretched to an annual energy, peak and minimum, all three exactly.

    Every hour is placed between 0 and 1 by where it lies between the shape's own minimum and
    maximum, raised to a power, and mapped onto [p_min, p_max]:

        u = (x - x_min) / (x_max - x_min)
        y = p_min + (p_max - p_min) * u ** gamma

    The hour of the shape's minimum lands on p_min and the hour of its maximum on p_max, whatever
    gamma is; gamma (stretch_gamma) sets the energy. The order of the hours is kept, so the peak and
    the low stay at the same hours.
    """
    position = position_in_range(shape)
    gamma = stretch_gamma(shape, energy_gwh, p_max_mw, p_min_mw)
    return p_min_mw + (p_max_mw - p_min_mw) * position ** gamma


def grown(values: np.ndarray, base_year: int, year: int, energy_pct: float, peak_pct: float,
          min_pct: float) -> np.ndarray:
    """A curve in a plan year: energy, peak and minimum each grown from the base year at its rate.

    With three equal rates the curve is simply scaled. Otherwise it is reshaped to meet all three
    exactly (stretch_profile). When the three cannot all be met (the energy would put the mean above
    the peak, say), the curve is scaled by the energy growth alone: its energy is right, and its peak
    and minimum grow with it.
    """
    years = year - int(base_year)
    energy_factor = (1.0 + float(energy_pct) / 100.0) ** years
    peak_factor = (1.0 + float(peak_pct) / 100.0) ** years
    min_factor = (1.0 + float(min_pct) / 100.0) ** years

    same_rate = abs(energy_factor - peak_factor) < 1e-12 and abs(energy_factor - min_factor) < 1e-12
    is_flat = values.max() - values.min() < 1e-9
    if same_rate or is_flat:
        return values * energy_factor

    base = facts(values)
    energy_gwh = base["energy_gwh"] * energy_factor
    peak_mw = base["peak_mw"] * peak_factor
    min_mw = base["min_mw"] * min_factor
    mean_mw = energy_gwh * 1000.0 / HOURS_PER_YEAR
    if not min_mw < mean_mw < peak_mw:
        return values * energy_factor
    try:
        return stretch_profile(values, energy_gwh, peak_mw, min_mw)
    except ValueError:
        return values * energy_factor


def to_target(values: np.ndarray, energy_gwh: float, peak_mw: float, min_mw) -> np.ndarray:
    """A curve reshaped to a given energy and peak (and minimum).

    Without a minimum, the base curve's lowest hour is scaled with the peak, so the ratio of the
    lowest hour to the highest stays as it was.
    """
    base = facts(values)
    if min_mw is None or pd.isna(min_mw):
        min_mw = base["min_mw"] * peak_mw / base["peak_mw"]
    try:
        return stretch_profile(values, energy_gwh, peak_mw, float(min_mw))
    except ValueError:
        # the three cannot all be met: keep the energy right
        return values * energy_gwh / base["energy_gwh"]


def target_for(inputs: Inputs, name: str, year: int):
    """The demand_targets row for a demand in a year, or None when the scenario gives none."""
    if not inputs.has("demand_targets"):
        return None
    targets = inputs.demand_targets
    found = targets[(targets["name"] == name) & (targets["year"] == year)]
    if found.empty:
        return None
    return found.iloc[0]


# =================================================================================================
# The demand of every node in a plan year
# =================================================================================================
def demand_by_bus(inputs: Inputs, year: int) -> pd.DataFrame:
    """Hourly MW per node in a plan year: the sum of the node's active curves, each grown.

    8,760 rows; one column per node that has demand (a neighbour may have one too: demand outside
    Cambodia that Cambodia serves).
    """
    curves = inputs.demand_curves
    demands = inputs.demands
    total = {}
    for _, demand in demands[demands["active"]].iterrows():
        base_curve = curves[demand["curve"]].to_numpy(dtype=float)
        target = target_for(inputs, demand["name"], year)
        if target is not None:
            in_year = to_target(base_curve, float(target["energy_gwh"]), float(target["peak_mw"]),
                                target.get("min_mw"))
        else:
            in_year = grown(base_curve, demand["base_year"], year, demand["energy_growth_pct"],
                            demand["peak_growth_pct"], demand["min_growth_pct"])
        bus = str(demand["bus"])
        if bus not in total:
            total[bus] = np.zeros(HOURS_PER_YEAR)
        total[bus] = total[bus] + in_year
    return pd.DataFrame(total)


def demand_summary(inputs: Inputs, plan_years: list[int]) -> pd.DataFrame:
    """Energy, peak, minimum and load factor of every node's demand, in the base year and each plan year."""
    rows = []
    demands = inputs.demands[inputs.demands["active"]]

    # ---- the base year, as the curves stand -----------------------------------------------------------
    for bus, group in demands.groupby("bus"):
        base_total = np.zeros(HOURS_PER_YEAR)
        for _, demand in group.iterrows():
            base_total = base_total + inputs.demand_curves[demand["curve"]].to_numpy(dtype=float)
        base_year = int(group["base_year"].iloc[0])
        rows.append({"bus": bus, "year": base_year, "kind": "base year", **facts(base_total)})

    # ---- the plan years -------------------------------------------------------------------------------
    for year in plan_years:
        by_bus = demand_by_bus(inputs, year)
        for bus in by_bus.columns:
            rows.append({"bus": bus, "year": year, "kind": "plan year", **facts(by_bus[bus].to_numpy())})
    return pd.DataFrame(rows)
