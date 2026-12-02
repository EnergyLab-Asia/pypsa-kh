# PyPSA-KH

A capacity expansion model of the Cambodian power system, built with PyPSA and solved with HiGHS.
It follows the design of PyPSA-LA: myopic planning over 2030, 2035 and 2040, inputs as plain
tables, results as CSV files and one shareable HTML report that holds every input and result.

Cambodia is **one node** (`KH`) with no limits inside the country. Laos and Thailand are the
neighbours it imports from. Every generator is entered plant by plant, with its site, and the
hydro plants get their energy from the GloFAS river flow at their site. One weather year, **2013**,
is used throughout: river flow, sunshine, wind and the demand shape.

## Quick start

```
conda env create -f environment.yml        (or use an environment with PyPSA 1.3, e.g. pypsa-la)
conda activate pypsa-kh

python run_model.py scenario_data/baseline                 the model chooses what to build
python run_model.py scenario_data/pdp_scenario4            the PDP's own plan, fixed
python run_model.py scenario_data/pypsa_kh_inputs.xlsx --name my_case   from the Excel workbook
```

An hourly run of the three plan years takes about a minute. Then open `results/<name>/report.html`:
one file, no server, no app, that can be sent to anyone. To inspect the inputs, open
`input_analysis/inputs.html`.

Running the model needs only this repository: `scenario_data/` holds everything a run reads.

## The two scenarios

| Scenario | What is fixed | What the model decides |
|---|---|---|
| `baseline` | the plants standing or being built (GEM, Sep 2026); every hydro dam and biomass plant of the PDP at its year; no new coal (as in the PDP); the Lao and Thai import phases | solar, wind, batteries and gas, from 2026 |
| `pdp_scenario4` | the same, plus every other project of the PDP's Table 4 at its year (solar, batteries, CCGTs) | nothing: any shortfall shows as unserved energy |

Comparing the two shows what the PDP's choices of solar, batteries and gas cost against the
least-cost choice. The report of every run has a section "Compared with the PDP".

## Where the inputs come from

| Input | Source |
|---|---|
| Every generator: technology, MW, status, year, site | GEM Global Integrated Power Tracker (Sep 2026); WRI / Open Development Cambodia for small hydro and biomass; the PDP's Table 4 for future projects; IRENA 2024 for total solar |
| Hydro energy and its months | GloFAS v4 river flow at each plant in 2013, against a design flow exceeded on 30% of the days |
| Hourly demand shape | PyPSA-Earth (GEGIS SSP2-RCP2.6, 2030, weather year 2013), moved to local time |
| Energy and peak of every year | the PDP (ADB report, Tables 2-3): medium growth with energy efficiency |
| Imports, by year | the PDP's Table 4: the Lao and Thai contract phases |
| Solar and wind profiles, potentials | ERA5 2013, west and east of the Mekong; the asean-energy-model renewable screening |
| Solar and gas investment | the PDP (Figure 5): investment over the MW added |
| Fuel prices, thermal costs | CCG Starter Kit for Cambodia |
| Wind and battery costs | PyPSA technology-data |

PyPSA-Earth's own demand level for Cambodia (9.2 TWh in 2030) is a third of the PDP's and below
what Cambodia uses today, so only its hourly shape is used.

The assumptions that move the answer most (all are in the `issues` table the report shows):

1. **Import price**: 60 USD/MWh for Laos and Thailand, without take-or-pay.
2. **Hydro energy**: a simplified inflow model (full output at the design flow or more, in
   proportion below); heads, turbines and storage are not known for most plants. The operating
   fleet comes out at a capacity factor of 0.51 in 2013, against EIA's national 0.47 (2021-2023).
3. **No reserve margin**: the PDP plans for 20% over the dry-season peak; the model meets every
   hour of one weather year at least cost.
4. **Thermal plants are always available**: no outages or maintenance are modelled.

## Preparing the inputs

The scenarios are built from `fixed_data/` by the tools in `src/tools/`, in this order:

```
python src/tools/extract_fixed_data.py      PyPSA-Earth's demand for Cambodia; GloFAS maps of the basin
python src/tools/download_glofas_cambodia.py   GloFAS daily river flow, 1995-2025 (Copernicus EWDS key)
python src/tools/build_plant_register.py    every generator -> fixed_data/plants/cambodia_generators.csv
python src/tools/glofas_hydro.py            each hydro plant's 2013 flow and energy -> fixed_data/hydro/
python src/tools/build_scenarios.py --force fixed_data -> scenario_data/baseline, pdp_scenario4, workbook

python src/tools/input_maps.py              input_analysis/maps/*.png
python src/tools/hydro_cascades_map.py      input_analysis/hydro_cascades.html
python src/tools/hydro_basin_report.py      input_analysis/hydro_basins.html
python src/tools/input_report.py            input_analysis/inputs.html
```

`extract_fixed_data.py` reads from the asean-energy-model repository next to this one; the others
read only `fixed_data/` and `scenario_data/`. `build_scenarios.py --force` overwrites edits made
to the scenario folders. `digitise_adb_pdp.py` turns the ADB report into the tables in
`fixed_data/adb_pdp_2022_2040/` (it needs `pdftotext`); `download_era5_cutouts.py` fetches ERA5
for other weather years (not used yet).

## Fixed data and the input analysis (not in git)

Two folders are **not in this repository** and are shared separately:

- `fixed_data/`: the data the tools read. Needed only to rebuild the scenarios or the analysis.
- `input_analysis/`: the maps and pages the tools write. Rebuilt at any time.

Download them here:

| Folder | Download |
|---|---|
| `fixed_data/` | [Fixed data (Google Drive)](https://drive.google.com/file/d/179Z6uK_tQacTAyLJf9bzjcoKV87gsDqO/view?usp=drive_link) |
| `input_analysis/` | [Input analysis (Google Drive)](https://drive.google.com/file/d/1q49zI4d91WnFKos5Ia40W80z_TzkVEN1/view?usp=drive_link) |

Put them at the top of the repository, next to `src/`.

```
fixed_data/
  adb_pdp_2022_2040/           the ADB report (PDF) and the tables digitised from it
  plants/cambodia_generators.csv   every generator (build_plant_register.py)
  hydro/                       GloFAS 2013 flow, design flow and energy of each hydro plant;
                               monthly flows of every year; catchment outlines (glofas_hydro.py)
  reference/                   costs, candidates and supply points kept from the earlier model
  renewable_profiles_2013.csv  hourly solar and wind profiles (ERA5, 2013)
  weather_cells.csv            the ERA5 cells behind the profiles
  raw/                         the raw data (see raw/README.md): ERA5 cutouts, solar and wind
                               atlases, renewable screening, GloFAS flow and river maps,
                               HydroBASINS, GEM, WRI / ODC, boundaries, OSM grid, PyPSA-Earth demand

input_analysis/
  inputs.html                  every input, the maps and charts: one self-contained page
  hydro_basins.html            the GloFAS basin analysis of every hydro plant
  hydro_cascades.html          which plants pass water to which (needs internet for the base map)
  hydro_cascades.csv           the table behind it
  maps/                        renewable resources, installed assets, regions, hydro plants on rivers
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
used. Each hydro plant has its own column in `hydro_monthly`: its share of the year's energy in
each month.

A scenario folder may hold `sources/`: CSV files the inputs were made from (the PDP tables, the
generator register, the GloFAS hydro table). A run copies them and the report carries them in its
"All data" section.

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
- **Hydro.** Each plant has an energy budget per month from its GloFAS flow; a plant of 100 MW or
  more may use it at any hour of the month, a smaller one is held to the month's average power.
- **Imports.** A supply point per neighbour at a price, limited by the import links: one link per
  PDP phase, in service from its year.
- **Cost reported.** Running costs plus the capital of what the model built. The capital of plants
  that stand or are fixed by the PDP is not counted.

## Layout

```
run_model.py                     the command line
src/pypsa_kh/                    settings, tables, inputs, workbook, demand, costs, network, run, results, report
src/tools/                       input preparation and analysis (see "Preparing the inputs")
scenario_data/                   the scenarios and the workbook
tests/                           python -m pytest   (-m "not solve" skips the optimisation)
fixed_data/, input_analysis/     shared separately (not in git)
```

The exercise material made for the first Cambodian workshop (rolling horizon, foresight, hydro
cascade input files, the two-node model) is kept in `../pypsa-kh-exercises`.
