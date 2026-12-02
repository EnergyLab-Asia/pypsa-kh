"""Tests of PyPSA-KH on the baseline scenario.

    python -m pytest                 everything (about a minute: one coarse solve of three plan years)
    python -m pytest -m "not solve"  the input and workbook tests only (seconds)
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pypsa_kh import demand, inputs, settings, workbook      # noqa: E402

BASELINE = ROOT / "scenario_data" / "baseline"


@pytest.fixture(scope="module")
def baseline() -> inputs.Inputs:
    """The baseline scenario, checked."""
    scenario = inputs.read_scenario(BASELINE)
    inputs.check_inputs(scenario, settings.make_config(scenario.settings))
    return scenario


# =================================================================================================
# Inputs
# =================================================================================================
def test_baseline_is_one_cambodian_node(baseline):
    assert baseline.domestic_buses() == ["KH"]
    assert set(baseline.neighbour_buses()) == {"LA", "TH"}


def test_imports_are_the_pdp_phases(baseline):
    """One link per neighbour in any year: Laos 3,095 MW and Thailand 700 MW in 2030, 1,000 MW in 2040."""
    for year, thailand in [(2030, 700), (2040, 1000)]:
        lines = inputs.links_in_service(baseline, year)
        by_neighbour = lines[lines["bus1"] == "KH"].groupby("bus0")["p_nom_mw"]
        assert (by_neighbour.size() == 1).all()
        assert by_neighbour.sum()["LA"] == pytest.approx(3095)
        assert by_neighbour.sum()["TH"] == pytest.approx(thailand)


def test_pdp_fleet_in_2040_follows_the_register():
    """Scenario pdp_scenario4 in 2040: the plants standing (GEM, Sep 2026) plus the PDP's additions.

    It differs from the ADB report's stated 2040 capacity where GEM is newer: Botum Sakor coal
    (the PDP's Royal Group, 700 MW) is cancelled and built as 900 MW of LNG; the dual-fuel engines
    are 800 MW, not 490; standing solar is IRENA's 878 MW, not the PDP's 705.
    """
    scenario = inputs.read_scenario(ROOT / "scenario_data" / "pdp_scenario4")

    def standing(table, carrier=None):
        rows = inputs.in_service_rows(table, 2040)
        if carrier is not None:
            rows = rows[rows["carrier"] == carrier]
        return rows["p_nom_mw"].sum()

    assert standing(scenario.dispatchable_plants, "coal") == pytest.approx(1730, abs=1)
    assert standing(scenario.dispatchable_plants, "hfo") == pytest.approx(800, abs=1)        # GEM: 200.3 + 200 + 200 + 200.2
    assert standing(scenario.dispatchable_plants, "lng") == pytest.approx(900 + 900)     # Botum Sakor + PDP CCGTs
    assert standing(scenario.dispatchable_plants, "biomass") == pytest.approx(107 + 172, abs=1)  # standing + PDP's yearly plants
    assert standing(scenario.renewable_plants) == pytest.approx(878 + 2450, abs=1)              # IRENA 2024 + PDP 2026-2040
    assert standing(scenario.storage_plants) == pytest.approx(620)
    assert standing(scenario.hydro_plants) == pytest.approx(2973, rel=0.01)                # the PDP's 2040 hydro


def test_hydro_energy_is_plausible(baseline):
    """GloFAS 2013 hydro: the operating fleet's capacity factor is near EIA's national 0.47 (2021-2023)."""
    hydro = baseline.hydro_plants
    operating = hydro[(hydro["status"] == "operating") & hydro["active"]]
    capacity_factor = operating["annual_gwh"].sum() / (operating["p_nom_mw"].sum() * 8.76)
    assert 0.40 < capacity_factor < 0.60
    # every plant's monthly profile is a column of hydro_monthly that adds to 1
    for column in hydro.loc[hydro["active"], "monthly_profile"].unique():
        assert baseline.hydro_monthly[column].sum() == pytest.approx(1, abs=1e-3), column


def test_unknown_setting_is_refused():
    with pytest.raises(KeyError):
        settings.make_config({"costs.discont_rate": 0.1})


def test_a_missing_bus_is_reported(baseline):
    broken = inputs.read_scenario(BASELINE)
    broken.hydro_plants.loc[0, "bus"] = "NOWHERE"
    with pytest.raises(ValueError, match="NOWHERE"):
        inputs.check_inputs(broken, settings.make_config(broken.settings))


def test_demand_grows_at_its_rates(baseline):
    """A curve grown for five years has the energy and the peak its rates give."""
    row = baseline.demands.iloc[0]
    base = baseline.demand_curves[row["curve"]].to_numpy(dtype=float)
    year = int(row["base_year"]) + 5
    grown = demand.grown(base, row["base_year"], year, row["energy_growth_pct"], row["peak_growth_pct"],
                         row["min_growth_pct"])
    assert grown.sum() == pytest.approx(base.sum() * (1 + row["energy_growth_pct"] / 100) ** 5, rel=1e-6)
    assert grown.max() == pytest.approx(base.max() * (1 + row["peak_growth_pct"] / 100) ** 5, rel=1e-6)


def test_demand_meets_the_pdp_targets(baseline):
    """In a plan year with a target, the curve has exactly the target's energy and peak."""
    by_bus = demand.demand_by_bus(baseline, 2035)
    target = baseline.demand_targets.set_index("year").loc[2035]
    assert by_bus["KH"].sum() / 1000 == pytest.approx(target["energy_gwh"], rel=1e-6)
    assert by_bus["KH"].max() == pytest.approx(target["peak_mw"], rel=1e-6)


# =================================================================================================
# The workbook: CSV -> Excel -> CSV gives the same inputs
# =================================================================================================
def test_workbook_round_trip(baseline, tmp_path):
    path = workbook.write_workbook(baseline, tmp_path / "inputs.xlsx")
    folder = workbook.workbook_to_scenario(path, tmp_path / "from_workbook")
    again = inputs.read_scenario(folder)
    inputs.check_inputs(again, settings.make_config(again.settings))

    assert set(again.tables) == set(baseline.tables)
    for name, table in baseline.tables.items():
        if name == "settings":
            continue
        other = again.tables[name]
        assert list(other.columns) == list(table.columns), name
        assert len(other) == len(table), name
        for column in table.columns:
            if pd.api.types.is_numeric_dtype(table[column]) and not pd.api.types.is_bool_dtype(table[column]):
                np.testing.assert_allclose(other[column].astype(float), table[column].astype(float),
                                           rtol=1e-9, equal_nan=True, err_msg=f"{name}.{column}")
            else:
                assert list(other[column]) == list(table[column]), f"{name}.{column}"


# =================================================================================================
# A coarse run
# =================================================================================================
@pytest.mark.solve
def test_run_writes_csv_results_and_report(monkeypatch, tmp_path):
    from pypsa_kh import run

    monkeypatch.setattr(settings, "RESULTS", tmp_path)
    folder = run.run_model(BASELINE, run_name="test_run", changes={"time.resolution_hours": 8}, progress=lambda text: None)

    system = pd.read_csv(folder / "tables" / "system.csv")
    regions = pd.read_csv(folder / "tables" / "regions.csv")
    capacity = pd.read_csv(folder / "tables" / "capacity.csv")
    assert list(system["plan_year"]) == [2030, 2035, 2040]

    # every node balances in every year: generation + received + storage + unserved = demand + sent
    supplied = regions["generation_gwh"] + regions["received_gwh"] + regions["storage_net_gwh"] + regions["unserved_gwh"]
    used = regions["demand_gwh"] + regions["sent_gwh"]
    np.testing.assert_allclose(supplied, used, atol=0.5)

    # hydro stays within its budgets
    hydro = pd.read_csv(folder / "tables" / "hydro.csv")
    assert (hydro["used_gwh"] <= hydro["budget_gwh"] + 1e-3).all()

    # what a year built is still there in the next year, as a vintage
    built_2030 = capacity[(capacity["plan_year"] == 2030)]["built_this_year_mw"].sum()
    standing_2035 = capacity[(capacity["plan_year"] == 2035) & (capacity["built_year"] == 2030)]["built_before_mw"].sum()
    assert standing_2035 == pytest.approx(built_2030, rel=1e-6)

    # the files a user works with are there
    for name in ("dispatch_2030.csv", "generators_2040.csv", "prices_2035.csv"):
        assert (folder / "hourly" / name).exists()
    assert (folder / "inputs_used" / "inputs" / "hydro_plants.csv").exists()
    assert (folder / "inputs_used" / "sources" / "table4_generation_plan_scenario4.csv").exists()
    assert (folder / "report.html").stat().st_size > 1_000_000
