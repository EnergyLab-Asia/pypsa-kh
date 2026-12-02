"""Run the model: every plan year in order (myopic), and write the results as CSV files.

Myopic planning: each plan year knows only its own demand, costs and weather. What it builds stays
(for its lifetime) and is the starting point of the years after, and it keeps the cost of the year
it was built in.

    run_model("scenario_data/baseline")                 a scenario folder of CSV files
    run_model("scenario_data/pypsa_kh_inputs.xlsx")     the Excel workbook: it is first imported into
                                                        scenario_data/<run name>/ as CSV files, and
                                                        the model then reads those

The finished folder, results/<run name>/, holds

    tables/        one CSV per result table, every plan year together (results.TABLES, vintages,
                   timings, demand_summary, input_costs)
    hourly/        the time series of each plan year (results.hourly_tables)
    inputs_used/   the scenario folder the run read: settings.csv and inputs/<table>.csv
    networks/      the solved PyPSA network of each plan year (.nc), for anyone who wants more
    manifest.json  settings, timings and versions
    report.html    the results report, made from the CSV files (report.py)
"""
from __future__ import annotations

import json
import logging
import shutil
import time
import warnings
from pathlib import Path

import highspy
import pandas as pd
import pypsa

from . import results, settings
from .costs import dispatchable_costs, technology_costs
from .demand import demand_summary
from .inputs import Inputs, check_inputs, in_service_rows, read_inputs, read_scenario, write_scenario
from .network import Built, build_network, extra_constraints

SMALLEST_BUILD_MW = 0.01        # an interior-point solution leaves specks smaller than this


# =================================================================================================
# The solver
# =================================================================================================
def hipo_is_installed() -> bool:
    """True if HiGHS's parallel interior-point solver is here (the highspy-extras package)."""
    solver = highspy.Highs()
    solver.setOptionValue("output_flag", False)
    return solver.setOptionValue("solver", "hipo") == highspy.HighsStatus.kOk


def with_available_solver(config: dict) -> tuple[dict, str]:
    """The configuration with a solver method this environment has, and a message if it had to change."""
    if config["solver"]["method"] != "hipo" or hipo_is_installed():
        return config, ""
    changed = {**config, "solver": {**config["solver"], "method": "choose"}}
    message = "HiPO is not installed (pip install highspy-extras): HiGHS chooses its own method instead."
    return changed, message


def solver_options(config: dict) -> dict:
    """What is passed to HiGHS."""
    threads = int(config["solver"]["threads"])
    options = {
        "threads": threads,
        "parallel": "on" if threads > 1 else "off",
        "output_flag": False,
        "random_seed": 1,
    }
    method = config["solver"]["method"]
    if method != "choose":
        options["solver"] = method
    if method in ("hipo", "ipx"):
        options["run_crossover"] = "on" if config["solver"]["crossover"] else "off"
    return options


def solve(network: pypsa.Network, config: dict) -> pypsa.Network:
    """Optimise one plan year; anything but optimal stops the run."""
    status, condition = network.optimize(
        solver_name="highs",
        solver_options=solver_options(config),
        extra_functionality=extra_constraints,
        include_objective_constant=False,
        log_to_console=False,
        progress=False,
    )
    if condition != "optimal":
        raise RuntimeError(f"{network.name}: the solver stopped with {status} / {condition}")
    return network


# =================================================================================================
# One plan year after another
# =================================================================================================
def new_vintages(network: pypsa.Network, year: int) -> list[dict]:
    """What this year built: each candidate's result (what stood before is in components of its own)."""
    rows = []
    for component, table in (("Generator", network.generators), ("StorageUnit", network.storage_units)):
        for name, plant in table[table["p_nom_extendable"]].iterrows():
            added = float(plant["p_nom_opt"])
            if added > SMALLEST_BUILD_MW:
                rows.append({
                    "component": component,
                    "name": name,
                    "year": year,
                    "mw": added,
                    "capital_cost": float(plant["capital_cost"]),
                    "lifetime_years": float(plant["lifetime"]),
                })
    return rows


def input_cost_table(inputs: Inputs, config: dict) -> pd.DataFrame:
    """The costs the model used, per plan year: what the candidates and every dispatchable plant cost.

    A record of the numbers behind the result, in the units a reader thinks in.
    """
    rows = []
    for year in config["plan_years"]:
        # ---- solar, wind, batteries ---------------------------------------------------------------
        for carrier, values in technology_costs(inputs, config, year).iterrows():
            rows.append({
                "plan_year": year,
                "item": carrier,
                "kind": "candidate technology",
                "overnight_usd_per_kw": values["overnight_usd_per_kw"],
                "lifetime_years": values["lifetime_years"],
                "capital_usd_per_kw_year": values["capital_cost"] / 1000.0,
                "marginal_cost_usd_per_mwh": values["marginal_cost"],
                "efficiency": values["round_trip_efficiency"],
            })
        # ---- dispatchable plants --------------------------------------------------------------------
        for _, plant in in_service_rows(inputs.dispatchable_plants, year).iterrows():
            values = dispatchable_costs(inputs, config, plant, year)
            rows.append({
                "plan_year": year,
                "item": plant["plant"],
                "kind": f"dispatchable ({plant['carrier']})",
                "overnight_usd_per_kw": values["overnight_usd_per_kw"] if values["extendable"] else None,
                "lifetime_years": values["lifetime_years"] if values["extendable"] else None,
                "capital_usd_per_kw_year": values["capital_cost"] / 1000.0 if values["extendable"] else None,
                "marginal_cost_usd_per_mwh": values["marginal_cost"],
                "efficiency": values["efficiency"],
                "fuel_usd_per_mwh_th": values["fuel_usd_per_mwh_th"],
                "tco2_per_mwh_electric": values["tco2_per_mwh_th"] / values["efficiency"],
            })
        # ---- imports ----------------------------------------------------------------------------------
        points = inputs.supply_points
        for _, point in points[points["active"]].iterrows():
            rows.append({
                "plan_year": year,
                "item": f"import {point['bus']}",
                "kind": "import",
                "marginal_cost_usd_per_mwh": float(point[f"price_{year}"]),
                "tco2_per_mwh_electric": float(point["tco2_per_mwh"]),
            })
    return pd.DataFrame(rows)


def clean_name(name: str) -> str:
    """A run name that is safe as a folder name."""
    if not name or not all(character.isalnum() or character in "-_" for character in name):
        raise ValueError("A run name may hold only letters, digits, - and _")
    return name


def prepare_scenario(source: str | Path, run_name: str | None) -> tuple[Path, str]:
    """The scenario folder a run reads, and the run's name.

    A scenario folder is used as it is; the run takes the folder's name unless one is given.
    A workbook is imported into scenario_data/<run name>/ first (the run takes the workbook's file
    name unless one is given), so that the CSV files are what the model read.
    """
    source = Path(source)
    if source.suffix.lower() in (".xlsx", ".xlsm"):
        name = clean_name(run_name or source.stem)
        folder = settings.SCENARIO_DATA / name
        write_scenario(read_inputs(source), folder)
        return folder, name

    scenario = read_scenario(source)
    return scenario.source, clean_name(run_name or scenario.source.name)


def run_model(source: str | Path, run_name: str | None = None, changes: dict | None = None,
              write_report: bool = True, progress=print) -> Path:
    """Solve every plan year of a scenario and write results/<run name>/. Returns that folder.

    source:   a scenario folder, or an Excel workbook
    changes:  settings to change on top of the scenario's own, {dotted key: value}
    """
    logging.getLogger("pypsa").setLevel(logging.ERROR)
    logging.getLogger("linopy").setLevel(logging.ERROR)
    warnings.filterwarnings("ignore", category=FutureWarning, module="pypsa")

    # ---- the inputs: always a folder of CSV files ---------------------------------------------------
    scenario_path, name = prepare_scenario(source, run_name)
    inputs = read_scenario(scenario_path)
    inputs.settings.update(changes or {})
    config = settings.make_config(inputs.settings)
    for note in check_inputs(inputs, config):
        progress(f"note: {note}")
    config, solver_message = with_available_solver(config)
    if solver_message:
        progress(solver_message)

    # ---- the results folder: clear only what this function writes ----------------------------------
    folder = settings.RESULTS / name
    (folder / "manifest.json").unlink(missing_ok=True)
    for part in ("tables", "hourly", "networks", "inputs_used"):
        if (folder / part).exists():
            shutil.rmtree(folder / part)
    for part in ("tables", "hourly", "networks"):
        (folder / part).mkdir(parents=True)
    write_scenario(inputs, folder / "inputs_used")
    # the data the scenario was made from (scenario_data/<name>/sources/), kept with the run for the report
    if (scenario_path / "sources").is_dir():
        shutil.copytree(scenario_path / "sources", folder / "inputs_used" / "sources")

    progress(f"Run '{name}': plan years {config['plan_years']}, {config['time']['resolution_hours']}-hour steps, "
             f"{config['solver']['threads']} solver threads")

    # ---- one plan year after another ---------------------------------------------------------------
    started = time.time()
    built = Built()
    collected = {table_name: [] for table_name in results.TABLES}
    timings = []

    for year in config["plan_years"]:
        build_started = time.time()
        network = build_network(inputs, config, year, built)
        solve_started = time.time()
        solve(network, config)
        solved = time.time()

        built_before = built
        built = built.add(new_vintages(network, year))
        tables = results.summarise(network, inputs, config, year, built, built_before)
        for table_name, table in tables.items():
            table = table.copy()
            table.insert(0, "plan_year", year)
            collected[table_name].append(table)

        results.write_hourly(network, inputs, folder, year)
        network.export_to_netcdf(folder / "networks" / f"network_{year}.nc")

        system = tables["system"].iloc[0]
        timings.append({
            "plan_year": year,
            "build_s": round(solve_started - build_started, 1),
            "solve_s": round(solved - solve_started, 1),
            "total_s": round(time.time() - build_started, 1),
        })
        progress(f"  {year}: solved in {solved - solve_started:.0f} s; cost {system['cost_musd']:,.0f} MUSD/yr, "
                 f"built {system['new_capacity_mw']:,.0f} MW, unserved {system['unserved_gwh']:,.1f} GWh")

    # ---- write the tables --------------------------------------------------------------------------
    tables_folder = folder / "tables"
    for table_name in results.TABLES:
        pd.concat(collected[table_name], ignore_index=True).to_csv(tables_folder / f"{table_name}.csv", index=False)
    built.vintages.to_csv(tables_folder / "vintages.csv", index=False)
    pd.DataFrame(timings).to_csv(tables_folder / "timings.csv", index=False)
    demand_summary(inputs, config["plan_years"]).to_csv(tables_folder / "demand_summary.csv", index=False)
    input_cost_table(inputs, config).to_csv(tables_folder / "input_costs.csv", index=False)

    manifest = {
        "run_name": name,
        "scenario": str(scenario_path),
        "source": str(source),
        "config": config,
        "wall_seconds": round(time.time() - started, 1),
        "finished": time.strftime("%Y-%m-%d %H:%M"),
        "versions": {"pypsa": pypsa.__version__, "pandas": pd.__version__},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")

    # ---- the report, from the CSV files just written -----------------------------------------------
    if write_report:
        from .report import write_report as make_report
        report_path = make_report(folder)
        progress(f"Report: {report_path}")

    progress(f"Run '{name}' finished in {(time.time() - started) / 60:.1f} min: {folder}")
    return folder
