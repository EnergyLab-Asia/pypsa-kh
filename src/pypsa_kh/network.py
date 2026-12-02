"""Build the PyPSA network of one plan year.

     1. time             8,760 hours, or fewer at a coarser resolution
     2. buses            Cambodia (one node, or more if the regions table has them); the neighbours
     3. demand           each node's hourly curve, grown to the plan year
     4. interconnections two one-way links per connection, one in each direction
     5. supply points    an import generator per neighbour, with its price and emission factor
     6. hydro            one generator per plant, with an energy budget for each month
     7. dispatchable     one generator per row of dispatchable_plants (coal, gas, oil, biomass); an
                         extendable one may grow between p_nom_min_mw and p_nom_max_mw
     8. other plants     renewable_plants (solar and wind, per node) and storage_plants (batteries)
     9. candidates       solar, wind and batteries the model may build at each node
    10. unserved energy  a generator of last resort at each Cambodian node

Vintages
--------
What an earlier plan year built (a vintage) is a component of its own, fixed at the MW built and
named by the plant and the year: "KH_W solar 2030". It has the plant's bus, profile and running
cost, no capital cost in the solve (its capital is in the results, at the price of the year it was
built in), and it leaves the network when its lifetime is over. The candidate itself ("KH_W solar")
is only what the year may add: its limits are what is left once the vintages are taken off.
network.meta["vintages"] says which component is which plant's vintage.

One rule is not built into PyPSA and is added when the problem is built (extra_constraints): the
monthly hydro budgets.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pypsa

from .costs import dispatchable_costs, technology_costs
from .demand import demand_by_bus, hours_of_year
from .inputs import Inputs, in_service_rows, links_in_service
from .settings import HOURS_PER_YEAR
from .tables import DISPATCHABLE_CARRIERS

NEW_COLUMNS = ["component", "name", "year", "mw", "capital_cost", "lifetime_years"]


def vintage_name(name: str, built_year: int) -> str:
    """The component of what a plant built in one year: "KH_W solar 2030"."""
    return f"{name} {int(built_year)}"


@dataclass
class Built:
    """What the earlier plan years built: one row per plant and year it was built in (a vintage)."""

    vintages: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=NEW_COLUMNS))

    def standing(self, year: int) -> pd.DataFrame:
        """The vintages still within their lifetime in a year."""
        if self.vintages.empty:
            return self.vintages
        retires = self.vintages["year"] + self.vintages["lifetime_years"]
        return self.vintages[retires > year]

    def standing_mw(self, name: str, year: int) -> float:
        """MW of one plant built earlier and still standing."""
        standing = self.standing(year)
        if standing.empty:
            return 0.0
        return float(standing.loc[standing["name"] == name, "mw"].sum())

    def vintages_of(self, name: str, year: int) -> pd.Series:
        """MW of one plant still standing in a year, by the year it was built in (may be empty)."""
        standing = self.standing(year)
        if standing.empty:
            return pd.Series(dtype=float)
        own = standing[standing["name"] == name]
        return own.groupby("year")["mw"].sum().astype(float)

    def capital_per_year(self, year: int) -> float:
        """What the standing vintages cost per year, each at the price of the year it was built in."""
        standing = self.standing(year)
        if standing.empty:
            return 0.0
        return float((standing["mw"] * standing["capital_cost"]).sum())

    def add(self, rows: list[dict]) -> "Built":
        """A copy with more vintages."""
        if not rows:
            return Built(self.vintages.copy())
        new = pd.DataFrame(rows, columns=NEW_COLUMNS)
        if self.vintages.empty:
            return Built(new)
        return Built(pd.concat([self.vintages, new], ignore_index=True))


class TimeAxis:
    """The snapshots of a year, and how hourly series are brought to them."""

    def __init__(self, year: int, resolution_hours: int):
        hours = hours_of_year(year)
        self.step = int(resolution_hours)
        self.snapshots = hours[::self.step]

    def series(self, hourly) -> pd.Series:
        """An 8,760-hour series averaged over each snapshot."""
        values = np.asarray(hourly, dtype=float)
        if len(values) != HOURS_PER_YEAR:
            raise ValueError(f"An hourly series has {len(values)} values, not {HOURS_PER_YEAR}")
        averaged = values.reshape(-1, self.step).mean(axis=1)
        return pd.Series(averaged, index=self.snapshots)


# =================================================================================================
# The network
# =================================================================================================
def build_network(inputs: Inputs, config: dict, year: int, built: Built) -> pypsa.Network:
    """The network of one plan year, ready to solve."""
    network = pypsa.Network()
    network.name = f"pypsa-kh {year}"

    time_axis = TimeAxis(year, config["time"]["resolution_hours"])
    network.set_snapshots(time_axis.snapshots)
    network.snapshot_weightings.loc[:, :] = float(time_axis.step)

    network.meta = {
        "vintages": {},                     # component name -> {"of": plant, "year": year built}
        "plan_year": int(year),
        "resolution_hours": int(time_axis.step),
        "hydro_budgets_mwh": {},            # generator name -> twelve monthly budgets
        "domestic_buses": inputs.domestic_buses(),
    }

    costs = technology_costs(inputs, config, year)
    active_lines = links_in_service(inputs, year)

    add_buses_and_carriers(network, inputs)
    add_demand(network, inputs, year, time_axis)
    add_interconnections(network, active_lines)
    add_supply_points(network, inputs, config, year)
    add_hydro(network, inputs, config, year, time_axis)
    add_dispatchable(network, inputs, config, year, built)
    add_renewable_plants(network, inputs, year, time_axis)
    add_storage_plants(network, inputs, config, year, costs)
    add_candidates(network, inputs, config, year, time_axis, costs, built)
    add_unserved(network, inputs, config)
    block_flows_into_neighbours_without_demand(network, inputs)
    add_emissions_cap(network, config, year)

    return network


# =================================================================================================
# 2. Buses and carriers
# =================================================================================================
def add_buses_and_carriers(network: pypsa.Network, inputs: Inputs) -> None:
    """The nodes; a carrier per technology and per import origin, with its CO2."""
    for carrier in ["AC", "hydro", "solar", "onwind", "battery", "unserved"]:
        network.add("Carrier", carrier, co2_emissions=0.0)

    points = inputs.supply_points
    for _, point in points.iterrows():
        network.add("Carrier", f"import {point['bus']}", co2_emissions=float(point["tco2_per_mwh"]))

    for _, region in inputs.regions.iterrows():
        network.add("Bus", region["bus"], carrier="AC", x=float(region["longitude"]),
                    y=float(region["latitude"]), country=region["country"])


# =================================================================================================
# 3. Demand
# =================================================================================================
def add_demand(network: pypsa.Network, inputs: Inputs, year: int, time_axis: TimeAxis) -> None:
    """One load per node that has demand."""
    by_bus = demand_by_bus(inputs, year)
    for bus in by_bus.columns:
        network.add("Load", f"demand {bus}", bus=bus, p_set=time_axis.series(by_bus[bus].to_numpy()))


# =================================================================================================
# 4. Interconnections, and 5. supply points
# =================================================================================================
def add_interconnections(network: pypsa.Network, active_lines: pd.DataFrame) -> None:
    """Every row is a one-way link."""
    for _, line in active_lines.iterrows():
        network.add(
            "Link",
            line["link"],
            bus0=line["bus0"],
            bus1=line["bus1"],
            carrier="AC",
            p_nom=float(line["p_nom_mw"]),
            p_min_pu=0.0,
            efficiency=float(line["efficiency"]),
            marginal_cost=float(line["marginal_cost_usd_per_mwh"]),
        )


def add_supply_points(network: pypsa.Network, inputs: Inputs, config: dict, year: int) -> None:
    """An import generator at each active neighbour, with that country's price and emission factor."""
    co2_price = float(config["costs"]["co2_price"])
    points = inputs.supply_points
    for _, point in points[points["active"]].iterrows():
        price = float(point[f"price_{year}"])
        carbon_cost = co2_price * float(point["tco2_per_mwh"])
        settings = {}
        if "annual_limit_gwh" in point.index and pd.notna(point["annual_limit_gwh"]):
            settings["e_sum_max"] = float(point["annual_limit_gwh"]) * 1000.0
        network.add(
            "Generator",
            f"supply {point['bus']}",
            bus=point["bus"],
            carrier=f"import {point['bus']}",
            p_nom=float(point["p_nom_mw"]),
            efficiency=1.0,
            marginal_cost=price + carbon_cost,
            **settings,
        )


# =================================================================================================
# 6. Hydro
# =================================================================================================
def hydro_monthly_budgets(inputs: Inputs, year: int) -> pd.DataFrame:
    """The hydro plants in service in a plan year with their twelve monthly energy budgets (MWh).

    budget of a month = annual_gwh x the month's share in the plant's monthly profile.
    One row per plant: bus, p_nom, kind, and columns 1 to 12.
    """
    shares = inputs.hydro_monthly.set_index("month")
    rows = {}
    for _, plant in in_service_rows(inputs.hydro_plants, year).iterrows():
        row = {"bus": plant["bus"], "p_nom": float(plant["p_nom_mw"]), "kind": plant["kind"]}
        annual_mwh = float(plant["annual_gwh"]) * 1000.0
        for month in range(1, 13):
            row[month] = annual_mwh * float(shares.at[month, plant["monthly_profile"]])
        rows[plant["plant"]] = row
    return pd.DataFrame.from_dict(rows, orient="index")


def add_hydro(network: pypsa.Network, inputs: Inputs, config: dict, year: int, time_axis: TimeAxis) -> None:
    """One generator per hydro plant, and its monthly budgets kept on the network for the constraint.

    reservoir      every MW is available in every hour; the month's energy is the limit
    run_of_river   the plant cannot hold water back, so its power in every hour of a month is also
                   limited to the month's average: budget / (MW x hours in the month)
    """
    plants = hydro_monthly_budgets(inputs, year)
    hours = hours_of_year(year)
    budgets = {}

    for name, plant in plants.iterrows():
        p_nom = float(plant["p_nom"])
        if p_nom <= 0:
            continue
        p_max_pu = 1.0

        if plant["kind"] == "run_of_river":
            hourly_ceiling = np.ones(HOURS_PER_YEAR)
            for month in range(1, 13):
                in_month = hours.month == month
                hours_in_month = int(in_month.sum())
                average_share = float(plant[month]) / (p_nom * hours_in_month)
                hourly_ceiling[in_month] = min(1.0, average_share)
            p_max_pu = time_axis.series(hourly_ceiling)

        network.add("Generator", name, bus=plant["bus"], carrier="hydro", p_nom=p_nom, p_max_pu=p_max_pu,
                    marginal_cost=float(config["hydro"]["marginal_cost"]))
        budgets[name] = [float(plant[month]) for month in range(1, 13)]

    network.meta["hydro_budgets_mwh"] = budgets


# =================================================================================================
# 7. Dispatchable plants
# =================================================================================================
def carrier_of(plant: pd.Series) -> str:
    """The network carrier of a dispatchable plant: its family and its name, so that it has its own CO2."""
    family = DISPATCHABLE_CARRIERS[str(plant["carrier"])].lower()
    return f"{family} {plant['plant']}"


def add_vintages(network: pypsa.Network, component: str, name: str, built: Built, year: int, **settings) -> float:
    """One fixed component per earlier build of a plant that still stands. Returns their MW in all."""
    total = 0.0
    for built_year, mw in built.vintages_of(name, year).items():
        label = vintage_name(name, built_year)
        network.add(component, label, p_nom=float(mw), **settings)
        network.meta["vintages"][label] = {"of": name, "year": int(built_year)}
        total += float(mw)
    return total


def room_to_build(row: pd.Series, standing_mw: float) -> tuple[float, float]:
    """The least and the most MW a candidate may add, once what already stands is taken off its limits."""
    least = 0.0
    if pd.notna(row["p_nom_min_mw"]):
        least = max(0.0, float(row["p_nom_min_mw"]) - standing_mw)
    most = np.inf
    if pd.notna(row["p_nom_max_mw"]):
        most = max(0.0, float(row["p_nom_max_mw"]) - standing_mw)
    most = max(most, least)
    return least, most


def add_dispatchable(network: pypsa.Network, inputs: Inputs, config: dict, year: int, built: Built) -> None:
    """One generator per dispatchable plant in service.

    Today's MW (p_nom_mw) is fixed, and so is each earlier build ("<plant> <year>"). A plant with the
    extendable tickbox (and planning.thermal_candidates on) is also a candidate, named as the plant,
    that may add what is left of p_nom_max_mw (and must reach p_nom_min_mw); its MW today is then
    named "<plant> existing". Costs are the plant's own, or its carrier's defaults. An annual limit
    applies to today's MW only.
    """
    may_build = bool(config["planning"]["thermal_candidates"])
    for _, plant in in_service_rows(inputs.dispatchable_plants, year).iterrows():
        name = plant["plant"]
        values = dispatchable_costs(inputs, config, plant, year)
        carrier = carrier_of(plant)
        network.add("Carrier", carrier, co2_emissions=float(values["tco2_per_mwh_th"]))

        settings = {
            "bus": plant["bus"],
            "carrier": carrier,
            "marginal_cost": float(values["marginal_cost"]),
            "efficiency": float(values["efficiency"]),
            "p_max_pu": values["availability"],
            "p_min_pu": values["min_stable_share"] * values["availability"],
        }
        limit = {}
        if pd.notna(plant["annual_limit_gwh"]):
            limit["e_sum_max"] = float(plant["annual_limit_gwh"]) * 1000.0

        built_before = add_vintages(network, "Generator", name, built, year, **settings)
        today = float(plant["p_nom_mw"])
        can_build = values["extendable"] and may_build

        if today > 0:
            fixed_name = f"{name} existing" if can_build else name
            network.add("Generator", fixed_name, p_nom=today, **settings, **limit)
        if not can_build:
            continue

        least, most = room_to_build(plant, today + built_before)
        if most <= 0:
            continue
        network.add("Generator", name, p_nom_extendable=True, p_nom_min=least, p_nom_max=most,
                    capital_cost=float(values["capital_cost"]), lifetime=float(values["lifetime_years"]),
                    **settings)


# =================================================================================================
# 8. Renewable and storage plants
# =================================================================================================
def add_profiled_total(network: pypsa.Network, name: str, plants: pd.DataFrame, time_axis: TimeAxis,
                       profiles: pd.DataFrame) -> None:
    """Several plants of one carrier and node as one generator: total MW, capacity-weighted profile."""
    total = float(plants["p_nom_mw"].sum())
    if total <= 0:
        return
    weighted = np.zeros(HOURS_PER_YEAR)
    for _, plant in plants.iterrows():
        weighted += float(plant["p_nom_mw"]) * profiles[plant["profile"]].to_numpy(dtype=float)

    first = plants.iloc[0]
    network.add("Generator", name, bus=first["bus"], carrier=first["carrier"], p_nom=total,
                p_max_pu=time_axis.series(weighted / total))


def add_renewable_plants(network: pypsa.Network, inputs: Inputs, year: int, time_axis: TimeAxis) -> None:
    """Solar and wind in service, one generator per node and carrier with its plants' capacity-weighted
    profile: the operating plants as "existing solar KH_W", the others as "planned solar KH_W"."""
    table = in_service_rows(inputs.renewable_plants, year)
    if table.empty:
        return
    profiles = inputs.renewable_profiles
    operating = table["status"].str.lower() == "operating"
    for label, group in (("existing", table[operating]), ("planned", table[~operating])):
        for (bus, carrier), plants in group.groupby(["bus", "carrier"]):
            add_profiled_total(network, f"{label} {carrier} {bus}", plants, time_axis, profiles)


def add_storage_plants(network: pypsa.Network, inputs: Inputs, config: dict, year: int, costs: pd.DataFrame) -> None:
    """Batteries in service, each its own storage unit. Empty hours or efficiency take the defaults."""
    if not inputs.has("storage_plants"):
        return
    for _, plant in in_service_rows(inputs.storage_plants, year).iterrows():
        round_trip = plant["round_trip_efficiency"]
        if pd.isna(round_trip):
            round_trip = costs.at["battery", "round_trip_efficiency"]
        hours = plant["storage_hours"]
        if pd.isna(hours):
            hours = config["costs"]["battery_hours"]
        one_way = float(round_trip) ** 0.5
        network.add("StorageUnit", plant["plant"], bus=plant["bus"], carrier="battery",
                    p_nom=float(plant["p_nom_mw"]), max_hours=float(hours), efficiency_store=one_way,
                    efficiency_dispatch=one_way, cyclic_state_of_charge=True)


# =================================================================================================
# 9. Candidates
# =================================================================================================
def add_candidates(network: pypsa.Network, inputs: Inputs, config: dict, year: int, time_axis: TimeAxis,
                   costs: pd.DataFrame, built: Built) -> None:
    """What the model may build: solar and wind per node, and batteries.

    Each earlier build that still stands is a fixed component of its own ("KH_W solar 2030"). The
    candidate may add what is left of p_nom_max_mw once those are taken off, and must reach
    p_nom_min_mw with them. A candidate that is no longer offered keeps its vintages.
    """
    profiles = inputs.renewable_profiles
    for _, row in inputs.candidates.iterrows():
        name = row["candidate"]
        carrier = row["carrier"]
        common = {"bus": row["bus"], "carrier": carrier, "marginal_cost": float(costs.at[carrier, "marginal_cost"])}

        if carrier == "battery":
            one_way = float(costs.at["battery", "round_trip_efficiency"]) ** 0.5
            component = "StorageUnit"
            common.update(max_hours=float(config["costs"]["battery_hours"]), efficiency_store=one_way,
                          efficiency_dispatch=one_way, cyclic_state_of_charge=True)
        else:
            component = "Generator"
            common["p_max_pu"] = time_axis.series(profiles[row["profile"]].to_numpy(dtype=float))

        standing = add_vintages(network, component, name, built, year, **common)
        if not bool(row["active"]):
            continue

        least, most = room_to_build(row, standing)
        if most <= 0:
            continue                                   # its whole potential is built
        network.add(component, name, p_nom_extendable=True, p_nom_min=least, p_nom_max=most,
                    capital_cost=float(costs.at[carrier, "capital_cost"]),
                    lifetime=float(costs.at[carrier, "lifetime_years"]), **common)


# =================================================================================================
# 10. Unserved energy, neighbours, emissions
# =================================================================================================
# A neighbour's unserved energy costs this much more than Cambodia's (USD/MWh): at the same price the
# solver could leave a shortfall in the neighbour and send that "energy" on, a loop of nothing.
NEIGHBOUR_UNSERVED_PREMIUM = 1.0


def add_unserved(network: pypsa.Network, inputs: Inputs, config: dict) -> None:
    """A generator of last resort on each Cambodian node, and on a neighbour that has demand but no supply."""
    price = float(config["costs"]["unserved_energy"])
    domestic = inputs.domestic_buses()
    for bus in domestic:
        network.add("Generator", f"unserved {bus}", bus=bus, carrier="unserved", p_nom=1e5, marginal_cost=price)

    buses_with_load = set(network.loads["bus"])
    for bus in sorted(buses_with_load - set(domestic)):
        has_supply = (network.generators["bus"] == bus).any()
        if not has_supply:
            network.add("Generator", f"unserved {bus}", bus=bus, carrier="unserved", p_nom=1e5,
                        marginal_cost=price + NEIGHBOUR_UNSERVED_PREMIUM)


def block_flows_into_neighbours_without_demand(network: pypsa.Network, inputs: Inputs) -> None:
    """A neighbour without demand in the model cannot take power.

    The neighbours are sources of imports. Without this, power could go West -> Thailand and vanish
    (there is no demand there to take it), or use a neighbour as a free detour. The links into such a
    neighbour stay in the network with p_max_pu = 0, so the report still shows them. To model an
    export, give the neighbour a demand curve (a row of demands on its bus).
    """
    domestic = set(inputs.domestic_buses())
    with_load = set(network.loads["bus"])
    links = network.links
    for bus in network.buses.index:
        if bus in domestic or bus in with_load:
            continue
        into = links.index[links["bus1"] == bus]
        network.links.loc[into, "p_max_pu"] = 0.0


def add_emissions_cap(network: pypsa.Network, config: dict, year: int) -> None:
    """An optional cap on the year's CO2, imports included."""
    caps = config["emissions"]["cap_mt"]
    if caps.get(year) is None:
        return
    network.add("GlobalConstraint", "co2_cap", type="primary_energy", carrier_attribute="co2_emissions",
                sense="<=", constant=float(caps[year]) * 1e6)


# =================================================================================================
# The constraint added when the problem is built
# =================================================================================================
def monthly_hydro_limit(network: pypsa.Network, snapshots: pd.DatetimeIndex) -> None:
    """Each hydro plant's energy in each month <= that month's budget."""
    budgets = network.meta["hydro_budgets_mwh"]
    if not budgets:
        return
    model = network.model
    dispatch = model["Generator-p"]
    names = list(budgets)
    hours_each = network.snapshot_weightings.generators

    for month in range(1, 13):
        in_month = snapshots[snapshots.month == month]
        if len(in_month) == 0:
            continue
        weights = hours_each.loc[in_month].rename_axis("snapshot").to_xarray()
        energy = (dispatch.loc[in_month, names] * weights).sum("snapshot")
        limit = pd.Series({name: budgets[name][month - 1] for name in names})
        limit.index.name = "name"
        model.add_constraints(energy <= limit.to_xarray(), name=f"hydro_monthly_energy_{month:02d}")


def extra_constraints(network: pypsa.Network, snapshots: pd.DatetimeIndex) -> None:
    """The custom constraints; PyPSA calls this while it builds the problem."""
    monthly_hydro_limit(network, snapshots)
