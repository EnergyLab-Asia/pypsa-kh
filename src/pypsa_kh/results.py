"""The result tables of a solved plan year. Everything here ends up as a CSV file.

    results/<run>/tables/<table>.csv     one file per table, every plan year together
    results/<run>/hourly/<name>_<year>.csv  the time series of each plan year

The cost reported for a year is what Cambodia pays:

    running   fuel and O&M of plants, imports at their price, link charges, unserved energy
  + capital   every vintage built by the model, at the price of the year it was built in

The capital of plants that stand or are committed today is sunk and left out. Costs are in the
same money in every year and are not discounted.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pypsa

from .inputs import Inputs
from .network import Built, vintage_name

# The tables of tables/, in the order they are written
TABLES = ["system", "capacity", "generation", "hydro", "links", "regions", "monthly", "cost_parts", "plants"]

# The technologies in the order they are stacked in charts
TECHNOLOGY_ORDER = ["Hydro", "Coal", "Gas", "Oil", "Biomass", "Solar", "Wind", "Battery", "Imports", "Unserved"]
RENEWABLE_TECHNOLOGIES = ["Hydro", "Solar", "Wind", "Biomass"]


def technology(carrier: str) -> str:
    """The display name of a carrier."""
    for prefix, name in (("coal", "Coal"), ("gas", "Gas"), ("oil", "Oil"), ("biomass", "Biomass"),
                         ("import", "Imports")):
        if carrier.startswith(prefix):
            return name
    names = {"hydro": "Hydro", "solar": "Solar", "onwind": "Wind", "battery": "Battery", "unserved": "Unserved"}
    return names.get(carrier, carrier)


# =================================================================================================
# Every table of one plan year
# =================================================================================================
def summarise(network: pypsa.Network, inputs: Inputs, config: dict, year: int,
              built: Built, built_before: Built) -> dict[str, pd.DataFrame]:
    """Every result table of one plan year."""
    domestic = inputs.domestic_buses()
    weights = network.snapshot_weightings.generators
    generators = network.generators
    links = network.links
    loads = network.loads

    # energy per snapshot, MWh
    output = network.generators_t.p.multiply(weights, axis=0)
    link_sent = network.links_t.p0.multiply(weights, axis=0)
    link_received = (-network.links_t.p1).multiply(weights, axis=0)
    load_energy = network.loads_t.p_set[loads.index].multiply(weights, axis=0)

    tables = {}
    tables["capacity"] = capacity_table(network, domestic, year, built, built_before)
    tables["generation"] = generation_table(network, output)
    tables["hydro"] = hydro_table(network, output)
    tables["links"] = link_table(network, inputs, link_sent, link_received)
    tables["regions"] = region_table(network, output, link_sent, link_received, load_energy)
    tables["monthly"] = monthly_table(network, domestic, output, link_received, weights)
    tables["cost_parts"] = cost_table(network, output, link_sent, built, year)
    tables["plants"] = plant_table(tables["capacity"], tables["generation"], generators)
    total_cost = float(tables["cost_parts"]["musd"].sum())

    # ---- emissions --------------------------------------------------------------------------------
    factor = generators["carrier"].map(network.carriers["co2_emissions"]).fillna(0.0)
    emissions = output.sum() * factor / generators["efficiency"]
    is_import = generators["carrier"].str.startswith("import")
    import_emissions = float(emissions[is_import].sum())
    domestic_emissions = float(emissions[~is_import].sum())

    # ---- demand and trade -------------------------------------------------------------------------
    domestic_loads = [name for name in loads.index if loads.at[name, "bus"] in domestic]
    other_loads = [name for name in loads.index if name not in domestic_loads]
    domestic_demand = float(load_energy[domestic_loads].sum().sum())
    other_demand = float(load_energy[other_loads].sum().sum())

    into_cambodia = links.index[~links["bus0"].isin(domestic) & links["bus1"].isin(domestic)]
    out_of_cambodia = links.index[links["bus0"].isin(domestic) & ~links["bus1"].isin(domestic)]
    imports = float(link_received[into_cambodia].sum().sum())
    exports = float(link_sent[out_of_cambodia].sum().sum())

    # ---- shares -----------------------------------------------------------------------------------
    capacity = tables["capacity"]
    generation = tables["generation"]
    home = generation[generation["bus"].isin(domestic) & (generation["technology"] != "Unserved")]
    is_renewable = home["technology"].isin(RENEWABLE_TECHNOLOGIES)
    supplied = float(home["gwh"].sum()) + imports / 1000.0
    variable = generation[generation["technology"].isin(["Solar", "Wind"])]

    system = {
        "demand_gwh": domestic_demand / 1000.0,
        "peak_demand_mw": float(network.loads_t.p_set[domestic_loads].sum(axis=1).max()),
        "other_demand_gwh": other_demand / 1000.0,
        "installed_mw": float(capacity["mw"].sum()),
        "new_capacity_mw": float(capacity["built_this_year_mw"].sum()),
        "cost_musd": total_cost,
        "cost_usd_per_mwh": total_cost * 1e6 / (domestic_demand + other_demand),
        "capital_musd": built.capital_per_year(year) / 1e6,
        "running_musd": total_cost - built.capital_per_year(year) / 1e6,
        "import_gwh": imports / 1000.0,
        "export_gwh": exports / 1000.0,
        "import_share_pct": 100.0 * (imports / 1000.0) / supplied if supplied else 0.0,
        "unserved_gwh": float(output.loc[:, generators["carrier"] == "unserved"].sum().sum()) / 1000.0,
        "unserved_hours": unserved_hours(network),
        "hydro_budget_gwh": float(tables["hydro"]["budget_gwh"].sum()),
        "hydro_used_gwh": float(tables["hydro"]["used_gwh"].sum()),
        "curtailed_gwh": float(variable["curtailed_gwh"].sum()),
        "emissions_domestic_mt": domestic_emissions / 1e6,
        "emissions_imports_mt": import_emissions / 1e6,
        "emissions_total_mt": (domestic_emissions + import_emissions) / 1e6,
        "emissions_kg_per_mwh": 1000.0 * (domestic_emissions + import_emissions) / domestic_demand,
        "renewable_share_pct": 100.0 * float(home.loc[is_renewable, "gwh"].sum()) / supplied if supplied else 0.0,
        "mean_price_usd_per_mwh": demand_weighted_price(network, domestic_loads),
        "objective_musd": float(network.objective) / 1e6,
    }
    tables["system"] = pd.DataFrame([system])
    return tables


def unserved_hours(network: pypsa.Network) -> int:
    """Hours with more than 0.1 MW unserved."""
    names = network.generators.index[network.generators["carrier"] == "unserved"]
    short = network.generators_t.p[names].sum(axis=1) > 0.1
    return int(network.snapshot_weightings.generators[short].sum())


def demand_weighted_price(network: pypsa.Network, load_names: list[str]) -> float:
    """The average marginal price paid by demand, USD/MWh: each hour's price weighted by its demand."""
    paid = 0.0
    energy = 0.0
    for name in load_names:
        bus = network.loads.at[name, "bus"]
        demand = network.loads_t.p_set[name]
        paid += float((demand * network.buses_t.marginal_price[bus]).sum())
        energy += float(demand.sum())
    return paid / energy if energy else float("nan")


# =================================================================================================
# The tables
# =================================================================================================
def capacity_table(network: pypsa.Network, domestic: list[str], year: int, built: Built,
                   built_before: Built) -> pd.DataFrame:
    """MW per component: existing, built before (a vintage), built this year (a candidate).

    plant: the plant a row belongs to (a vintage's candidate; otherwise the row's own name), so that
    a plant's rows can be added up. built_year: the year a vintage was built in (empty otherwise).
    """
    vintages = network.meta.get("vintages", {})
    rows = []
    for component, table in (("Generator", network.generators), ("StorageUnit", network.storage_units)):
        for name, plant in table.iterrows():
            if plant["carrier"] == "unserved" or plant["bus"] not in domestic:
                continue
            extendable = bool(plant["p_nom_extendable"])
            total = float(plant["p_nom_opt"] if extendable else plant["p_nom"])

            # which of the three kinds of MW this row holds
            existing = total
            before = 0.0
            this_year = 0.0
            if extendable:
                this_year = built.standing_mw(name, year) - built_before.standing_mw(name, year)
                existing = 0.0
                total = this_year                       # specks below the smallest build are dropped
            elif name in vintages:
                before = total
                existing = 0.0

            rows.append({
                "name": name,
                "plant": vintages[name]["of"] if name in vintages else name,
                "built_year": vintages[name]["year"] if name in vintages else np.nan,
                "component": component,
                "technology": technology(plant["carrier"]),
                "bus": plant["bus"],
                "candidate": extendable,
                "mw": total,
                "existing_mw": existing,
                "built_before_mw": before,
                "built_this_year_mw": this_year,
                "p_nom_min_mw": float(plant["p_nom_min"]) if extendable else total,
                "p_nom_max_mw": float(plant["p_nom_max"]) if extendable else total,
                "energy_mwh": total * float(plant["max_hours"]) if component == "StorageUnit" else np.nan,
            })
    return pd.DataFrame(rows)


def generation_table(network: pypsa.Network, output: pd.DataFrame) -> pd.DataFrame:
    """GWh, capacity factor, curtailment, running cost and market value of each generator; batteries too."""
    weights = network.snapshot_weightings.generators
    prices = network.buses_t.marginal_price
    hours = float(weights.sum())
    rows = []

    for name, plant in network.generators.iterrows():
        energy = float(output[name].sum())
        size = float(plant["p_nom_opt"] if plant["p_nom_extendable"] else plant["p_nom"])

        # what a profiled plant could have made, against what it made
        curtailed = 0.0
        if name in network.generators_t.p_max_pu and plant["carrier"] in ("solar", "onwind"):
            possible = float((network.generators_t.p_max_pu[name] * weights).sum()) * size
            curtailed = max(0.0, possible - energy)

        # the average price the plant earned, where it made anything
        value = np.nan
        if energy > 1.0:
            value = float((output[name] * prices[plant["bus"]]).sum()) / energy

        rows.append({
            "name": name,
            "technology": technology(plant["carrier"]),
            "bus": plant["bus"],
            "mw": size,
            "gwh": energy / 1000.0,
            "discharge_gwh": np.nan,
            "capacity_factor": energy / (size * hours) if size > 1e-6 else np.nan,
            "curtailed_gwh": curtailed / 1000.0,
            "marginal_cost_usd_per_mwh": float(plant["marginal_cost"]),
            "running_cost_musd": energy * float(plant["marginal_cost"]) / 1e6,
            "value_usd_per_mwh": value,
        })

    for name, unit in network.storage_units.iterrows():
        size = float(unit["p_nom_opt"] if unit["p_nom_extendable"] else unit["p_nom"])
        discharged = network.storage_units_t.p[name].clip(lower=0) * weights
        rows.append({
            "name": name,
            "technology": "Battery",
            "bus": unit["bus"],
            "mw": size,
            "gwh": 0.0,                                 # storage moves energy, it does not make it
            "discharge_gwh": float(discharged.sum()) / 1000.0,
            "capacity_factor": np.nan,
            "curtailed_gwh": 0.0,
            "marginal_cost_usd_per_mwh": float(unit["marginal_cost"]),
            "running_cost_musd": 0.0,
            "value_usd_per_mwh": np.nan,
        })
    return pd.DataFrame(rows)


def hydro_table(network: pypsa.Network, output: pd.DataFrame) -> pd.DataFrame:
    """Monthly budget against what was used, per hydro plant."""
    rows = []
    for name, budget in network.meta["hydro_budgets_mwh"].items():
        used = output[name].groupby(network.snapshots.month).sum()
        for month in range(1, 13):
            rows.append({
                "plant": name,
                "bus": network.generators.at[name, "bus"],
                "month": month,
                "budget_gwh": float(budget[month - 1]) / 1000.0,
                "used_gwh": float(used.get(month, 0.0)) / 1000.0,
            })
    return pd.DataFrame(rows, columns=["plant", "bus", "month", "budget_gwh", "used_gwh"])


def link_table(network: pypsa.Network, inputs: Inputs, sent: pd.DataFrame, received: pd.DataFrame) -> pd.DataFrame:
    """Each link's energy, use and congestion."""
    connection = inputs.interconnections.set_index("link")["connection"]
    weights = network.snapshot_weightings.generators
    hours = float(weights.sum())
    rows = []
    for name, link in network.links.iterrows():
        can_flow = float(link["p_max_pu"]) * float(link["p_nom"])
        full_hours = 0
        utilisation = 0.0
        if can_flow > 0:
            is_full = network.links_t.p0[name] >= 0.99 * can_flow
            full_hours = int(weights[is_full].sum())
            utilisation = 100.0 * float(sent[name].sum()) / (can_flow * hours)
        rows.append({
            "link": name,
            "connection": connection.get(name, ""),
            "bus0": link["bus0"],
            "bus1": link["bus1"],
            "p_nom_mw": float(link["p_nom"]),
            "may_flow": can_flow > 0,
            "price_usd_per_mwh": float(link["marginal_cost"]),
            "sent_gwh": float(sent[name].sum()) / 1000.0,
            "received_gwh": float(received[name].sum()) / 1000.0,
            "utilisation_pct": utilisation,
            "hours_full": full_hours,
        })
    columns = ["link", "connection", "bus0", "bus1", "p_nom_mw", "may_flow", "price_usd_per_mwh", "sent_gwh",
               "received_gwh", "utilisation_pct", "hours_full"]
    return pd.DataFrame(rows, columns=columns)


def region_table(network: pypsa.Network, output: pd.DataFrame, sent: pd.DataFrame, received: pd.DataFrame,
                 load_energy: pd.DataFrame) -> pd.DataFrame:
    """The energy balance and the price of each node."""
    weights = network.snapshot_weightings.generators
    generators = network.generators
    is_unserved = generators["carrier"] == "unserved"
    rows = []
    for bus in network.buses.index:
        here = generators["bus"] == bus
        storage_names = network.storage_units.index[network.storage_units["bus"] == bus]
        storage_net = 0.0
        if len(storage_names):
            storage_net = float(network.storage_units_t.p[storage_names].multiply(weights, axis=0).sum().sum())
        price = network.buses_t.marginal_price[bus]
        load_names = network.loads.index[network.loads["bus"] == bus]
        peak = 0.0
        if len(load_names):
            peak = float(network.loads_t.p_set[load_names].sum(axis=1).max())
        rows.append({
            "bus": bus,
            "demand_gwh": float(load_energy[load_names].sum().sum()) / 1000.0,
            "peak_demand_mw": peak,
            "generation_gwh": float(output.loc[:, here & ~is_unserved].sum().sum()) / 1000.0,
            "unserved_gwh": float(output.loc[:, here & is_unserved].sum().sum()) / 1000.0,
            "storage_net_gwh": storage_net / 1000.0,
            "received_gwh": float(received.loc[:, network.links["bus1"] == bus].sum().sum()) / 1000.0,
            "sent_gwh": float(sent.loc[:, network.links["bus0"] == bus].sum().sum()) / 1000.0,
            "mean_price_usd_per_mwh": float((price * weights).sum() / weights.sum()),
        })
    return pd.DataFrame(rows)


def monthly_table(network: pypsa.Network, domestic: list[str], output: pd.DataFrame, received: pd.DataFrame,
                  weights: pd.Series) -> pd.DataFrame:
    """GWh by technology and month in Cambodia: generation, imports and demand."""
    generators = network.generators
    month = network.snapshots.month
    at_home = generators.index[generators["bus"].isin(domestic)]
    names = generators.loc[at_home, "carrier"].map(technology)

    by_technology = output[at_home].T.groupby(names).sum().T
    table = by_technology.groupby(month).sum() / 1000.0

    links = network.links
    into_cambodia = links.index[~links["bus0"].isin(domestic) & links["bus1"].isin(domestic)]
    table["Imports"] = received[into_cambodia].sum(axis=1).groupby(month).sum() / 1000.0

    load_names = network.loads.index[network.loads["bus"].isin(domestic)]
    demand = network.loads_t.p_set[load_names].multiply(weights, axis=0).sum(axis=1)
    table["Demand"] = demand.groupby(month).sum() / 1000.0

    table.index.name = "month"
    return table.reset_index().melt(id_vars="month", var_name="technology", value_name="gwh")


def cost_table(network: pypsa.Network, output: pd.DataFrame, link_sent: pd.DataFrame, built: Built,
               year: int) -> pd.DataFrame:
    """The year's cost in parts: running cost per technology, capital per technology, link charges."""
    generators = network.generators
    storage = network.storage_units
    links = network.links

    # ---- running: energy x marginal cost ----------------------------------------------------------
    running = output.sum().multiply(generators["marginal_cost"]).fillna(0.0)
    running_by_technology = running.groupby(generators["carrier"].map(technology)).sum()
    transmission = float(link_sent.sum().multiply(links["marginal_cost"]).fillna(0.0).sum())

    # ---- capital: every standing vintage at the price of its own year -----------------------------
    capital_by_technology = {}
    for _, vintage in built.standing(year).iterrows():
        kind = "Other"
        # this year's build is the candidate itself; an earlier one is its own component
        for name in (vintage_name(vintage["name"], vintage["year"]), vintage["name"]):
            if name in generators.index:
                kind = technology(generators.at[name, "carrier"])
                break
            if name in storage.index:
                kind = "Battery"
                break
        paid = float(vintage["mw"]) * float(vintage["capital_cost"])
        capital_by_technology[kind] = capital_by_technology.get(kind, 0.0) + paid

    parts = []
    for name, value in capital_by_technology.items():
        parts.append({"part": f"{name}: capital", "technology": name, "kind": "capital", "musd": value / 1e6})
    for name, value in running_by_technology.items():
        parts.append({"part": f"{name}: running", "technology": name, "kind": "running", "musd": value / 1e6})
    parts.append({"part": "Transmission charges", "technology": "Transmission", "kind": "running",
                  "musd": transmission / 1e6})
    return pd.DataFrame(parts)


def plant_table(capacity: pd.DataFrame, generation: pd.DataFrame, generators: pd.DataFrame) -> pd.DataFrame:
    """One row per plant of Cambodia: its MW (every vintage together) and its energy.

    This is the table to open first when asking "what did plant X do in year Y".
    """
    if capacity.empty:
        return pd.DataFrame(columns=["plant", "technology", "bus", "mw", "gwh", "capacity_factor"])
    energy = generation.set_index("name")
    rows = []
    for (plant, kind, bus), parts in capacity.groupby(["plant", "technology", "bus"], sort=False):
        names = [name for name in parts["name"] if name in energy.index]
        mw = float(parts["mw"].sum())
        gwh = float(energy.loc[names, "gwh"].sum())
        discharge = float(energy.loc[names, "discharge_gwh"].fillna(0.0).sum())
        rows.append({
            "plant": plant,
            "technology": kind,
            "bus": bus,
            "mw": mw,
            "existing_mw": float(parts["existing_mw"].sum()),
            "built_by_model_mw": float(parts["built_before_mw"].sum() + parts["built_this_year_mw"].sum()),
            "gwh": gwh,
            "discharge_gwh": discharge,
            "capacity_factor": gwh / (mw * 8.76) if mw > 1e-6 else np.nan,
            "curtailed_gwh": float(energy.loc[names, "curtailed_gwh"].sum()),
            "running_cost_musd": float(energy.loc[names, "running_cost_musd"].sum()),
        })
    return pd.DataFrame(rows)


# =================================================================================================
# Hourly series
# =================================================================================================
def hourly_tables(network: pypsa.Network, inputs: Inputs) -> dict[str, pd.DataFrame]:
    """The time series of one plan year, each a table with the snapshot as its first column.

        generators   MW of every generator (imports as "supply <bus>", unserved energy included)
        storage      MW of every battery: positive when it discharges, negative when it charges
        state_of_charge   MWh held by every battery
        links        MW sent into every one-way link
        demand       MW of every node's demand
        prices       marginal price of every node, USD/MWh
        dispatch     per Cambodian node and for Cambodia as a whole: MW by technology, with trade,
                     demand and price (the table the report's dispatch charts are made from)
    """
    series = {
        "generators": network.generators_t.p,
        "storage": network.storage_units_t.p,
        "state_of_charge": network.storage_units_t.state_of_charge,
        "links": network.links_t.p0,
        "demand": network.loads_t.p_set[network.loads.index],
        "prices": network.buses_t.marginal_price,
    }
    tables = {}
    for name, frame in series.items():
        table = frame.round(3).copy()
        table.index.name = "snapshot"
        tables[name] = table.reset_index()
    tables["dispatch"] = dispatch_table(network, inputs)
    return tables


def dispatch_of(network: pypsa.Network, buses: list[str], domestic: list[str]) -> pd.DataFrame:
    """MW by technology for a set of Cambodian nodes, per snapshot.

    Supply columns are positive: one per technology, Battery discharge, Imports (from neighbours)
    and Transfers in (from the other Cambodian node). Use columns are negative: Battery charge,
    Exports and Transfers out. Then Demand and Price.
    """
    generators = network.generators
    links = network.links
    table = pd.DataFrame(index=network.snapshots)

    # ---- generation by technology -----------------------------------------------------------------
    here = generators[generators["bus"].isin(buses)]
    kinds = here["carrier"].map(technology)
    for kind in kinds.unique():
        names = list(kinds.index[kinds == kind])
        table[kind] = network.generators_t.p[names].sum(axis=1)

    # ---- batteries --------------------------------------------------------------------------------
    units = network.storage_units.index[network.storage_units["bus"].isin(buses)]
    if len(units):
        net = network.storage_units_t.p[list(units)]
        table["Battery discharge"] = net.clip(lower=0).sum(axis=1)
        table["Battery charge"] = net.clip(upper=0).sum(axis=1)

    # ---- trade with neighbours, and transfers between the Cambodian nodes ---------------------------
    other_nodes = [bus for bus in domestic if bus not in buses]
    from_abroad = links.index[links["bus1"].isin(buses) & ~links["bus0"].isin(domestic)]
    to_abroad = links.index[links["bus0"].isin(buses) & ~links["bus1"].isin(domestic)]
    from_node = links.index[links["bus1"].isin(buses) & links["bus0"].isin(other_nodes)]
    to_node = links.index[links["bus0"].isin(buses) & links["bus1"].isin(other_nodes)]
    table["Imports"] = (-network.links_t.p1[from_abroad]).sum(axis=1)
    table["Exports"] = (-network.links_t.p0[to_abroad]).sum(axis=1)
    if other_nodes:
        table["Transfers in"] = (-network.links_t.p1[from_node]).sum(axis=1)
        table["Transfers out"] = (-network.links_t.p0[to_node]).sum(axis=1)

    # ---- demand and price -------------------------------------------------------------------------
    load_names = list(network.loads.index[network.loads["bus"].isin(buses)])
    demand = network.loads_t.p_set[load_names]
    table["Demand"] = demand.sum(axis=1)

    # the price of several nodes together: each node's price weighted by its demand
    paid = pd.Series(0.0, index=network.snapshots)
    for name in load_names:
        paid = paid + demand[name] * network.buses_t.marginal_price[network.loads.at[name, "bus"]]
    table["Price"] = paid / table["Demand"].where(table["Demand"] > 0)
    return table


def dispatch_table(network: pypsa.Network, inputs: Inputs) -> pd.DataFrame:
    """dispatch_of for Cambodia as a whole (area KH) and for each of its nodes, one below the other."""
    domestic = inputs.domestic_buses()
    areas = {"KH": domestic}
    for bus in domestic:
        areas[bus] = [bus]

    parts = []
    for area, buses in areas.items():
        table = dispatch_of(network, buses, domestic).round(2)
        table.index.name = "snapshot"
        table = table.reset_index()
        table.insert(1, "area", area)
        parts.append(table)
    return pd.concat(parts, ignore_index=True).fillna(0.0)


def write_hourly(network: pypsa.Network, inputs: Inputs, folder: Path, year: int) -> None:
    """Write the hourly tables of one plan year to <folder>/hourly/<name>_<year>.csv."""
    target = folder / "hourly"
    target.mkdir(parents=True, exist_ok=True)
    for name, table in hourly_tables(network, inputs).items():
        table.to_csv(target / f"{name}_{year}.csv", index=False)
