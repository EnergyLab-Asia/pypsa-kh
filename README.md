# PyPSA-KH

A capacity expansion model of the Cambodian power system, built with PyPSA and solved with HiGHS.
It follows the design of PyPSA-LA: myopic planning over 2030, 2035 and 2040, inputs as plain
tables, results as CSV files and one shareable HTML report that holds every input and result.

Cambodia is **one node** (`KH`) with no limits inside the country. Laos and Thailand are the
neighbours it imports from. The data come from the ADB summary of Cambodia's **Power Development
Master Plan 2022-2040** (ADB TA 52096-001, February 2024), digitised in `fixed_data/adb_pdp_2022_2040/`.

## Quick start

```
conda activate pypsa-la          (or: conda env create -f environment.yml; conda activate pypsa-kh)

python run_model.py scenario_data/baseline                 the model chooses what to build
python run_model.py scenario_data/pdp_scenario4            the PDP's own plan, fixed
python run_model.py scenario_data/pypsa_kh_inputs.xlsx --name my_case   from the Excel workbook
```

An hourly run of the three plan years takes a few minutes. For a quick look, add
`--set time.resolution_hours=4`. Then open `results/<name>/report.html`: one file, no server, no
app, that can be sent to anyone.

## The two scenarios

| Scenario | What is fixed | What the model decides |
|---|---|---|
| `baseline` | the fleet standing before 2022; all coal (no new coal, as in the PDP); every hydro dam and biomass plant of the PDP at its year; the solar and battery projects online by 2025; the Lao and Thai import phases | solar, wind and batteries, and gas, from 2026 |
| `pdp_scenario4` | every project of the PDP's Table 4 at its year | nothing: any shortfall shows as unserved energy |

Comparing the two shows what the PDP's choices of solar, batteries and gas cost against the
least-cost choice. The report of every run has a section "Compared with the PDP".

## Where the inputs come from

| Input | Source |
|---|---|
| Energy and peak of every year | ADB report, Tables 2 and 3: medium growth with energy efficiency (Scenario 4's demand) |
| New plants and imports, by year | ADB report, Table 4 (110 projects) |
| Fleet standing before 2022 | worked out from the 2030 capacity the ADB report states, less Table 4's additions to 2030 |
| Solar and gas investment | ADB report, Figure 5: investment over the MW added (about 450 and 750 USD/kW) |
| Hourly demand shape | GEGIS synthetic shape, scaled to the PDP's 2025 |
| Existing hydro plants, monthly shares | WRI plant list; ERA5 runoff 2013 |
| Solar and wind profiles, potentials | ERA5 2013; the asean-energy-model renewable screening |
| Fuel prices, thermal costs | CCG Starter Kit for Cambodia |
| Wind and battery costs | PyPSA technology-data |

The ADB report gives no hydro energy, fuel or import prices, or plant performance. Those values
are assumptions; each is listed in the `issues` table, which the report shows. The ones that move
the answer most:

1. **Import price**: 60 USD/MWh for Laos and Thailand, without take-or-pay. The model buys imports
   only when they are cheaper than the alternative.
2. **Hydro energy**: every plant at the national capacity factor 0.47, one weather year.
3. **No reserve margin**: the PDP plans for 20% over the dry-season peak; the model meets every
   hour of one weather year at least cost.
4. **Thermal plants are always available**: no outages or maintenance are modelled.

## Digitised ADB data

`python src/tools/digitise_adb_pdp.py` reads the PDF (kept in `fixed_data/adb_pdp_2022_2040/`)
and writes one CSV per table and `adb_pdp_digitised.xlsx`:

- Tables 1-3 (demand, all six cases)
- Tables 4 and 5 (generation and imports, Scenario 4 and the contingency Scenario 5)
- the installed capacity stated for 2030 and 2040, and the fleet before 2022
- the investment requirements (Figures 5 and 7), and the unit costs they imply

The script stops if the lists do not add up to the capacity the report states for 2022, 2025 and
2040. The transmission asset list (Table 6) is not digitised: the model has one node.

`python src/tools/build_scenarios.py --force` rebuilds both scenarios and the workbook from
these tables and `fixed_data/reference/`; it overwrites edits.

## Fixed data

`fixed_data/` is **not in this repository**; it is shared separately. Put it at the top of the
repository, next to `src/`. Running the model does not need it: the scenario folders in
`scenario_data/` hold everything a run reads, and the ADB tables they were made from are copied
into each scenario's `sources/`. It is needed only to digitise the ADB report again or to rebuild
the scenarios.

```
fixed_data/
  adb_pdp_2022_2040/          the ADB report (PDF) and the tables digitised from it
  reference/                  demand curves, costs, hydro and renewable plant lists, supply points
  renewable_profiles_2013.csv hourly solar and wind profiles (ERA5, 2013)
  runoff_monthly_share_2013.csv
  weather_cells.csv
```

## Inputs: CSV files or the Excel workbook

The model only ever reads a scenario folder: `scenario_data/<name>/settings.csv` and
`inputs/<table>.csv`. A workbook is first written to such a folder. `src/pypsa_kh/tables.py`
describes every table and column; the workbook carries the same descriptions as comments.

```
python -m pypsa_kh.workbook to-csv   scenario_data/pypsa_kh_inputs.xlsx scenario_data/my_case
python -m pypsa_kh.workbook to-excel scenario_data/my_case my_case.xlsx
```

(`set PYTHONPATH=src` first.)

`demand_targets` gives each year's energy and peak. In a plan year that has a target, the hourly
curve is reshaped to meet both exactly. In a year without one, the growth rates of `demands` are
used.

A scenario folder may hold `sources/`: CSV files the inputs were made from. A run copies them
and the report carries them in its "All data" section.

## Results

`results/<name>/` holds

| Path | What |
|---|---|
| `report.html` | the report: findings, pathway, capacity, comparison with the PDP, energy, demand, hydro, hourly dispatch, imports, prices, costs, plants, inputs and issues; and in "All data", every input, source and result CSV file, to view, filter and save |
| `tables/*.csv` | one file per result table, every plan year together |
| `hourly/*_<year>.csv` | time series: dispatch, generators, storage, state of charge, links, demand, prices |
| `inputs_used/` | the scenario the run read, with its sources |
| `networks/network_<year>.nc` | the solved PyPSA networks (not in the report) |

The report is made from the CSV files only, so it can be rebuilt at any time:
`python -m pypsa_kh.report results/<name>`.

## How the model works

- **Myopic planning.** Each plan year is solved on its own, in order. What a year builds stays for
  its lifetime, as a fixed plant in the years after.
- **Hydro.** Each plant has an energy budget per month; a run-of-river plant is also held to the
  month's average power.
- **Imports.** A supply point per neighbour at a price, limited by the import links: one link per
  PDP phase, in service from its year.
- **Cost reported.** Running costs plus the capital of what the model built. The capital of plants
  that stand or are fixed by the PDP is not counted.

## Layout

```
run_model.py                     the command line
src/pypsa_kh/                    settings, tables, inputs, workbook, demand, costs, network, run, results, report
src/tools/digitise_adb_pdp.py    the ADB report -> fixed_data/adb_pdp_2022_2040/
src/tools/build_scenarios.py     fixed_data/ -> scenario_data/baseline, pdp_scenario4 and the workbook
fixed_data/                    the digitised ADB data, reference tables, weather profiles
scenario_data/                   the scenarios and the workbook
tests/                           python -m pytest   (-m "not solve" skips the optimisation)
```

The exercise material made for the first Cambodian workshop (rolling horizon, foresight, hydro
cascade input files, the two-node model) is kept in `../pypsa-kh-exercises`.
