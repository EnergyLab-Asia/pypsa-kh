#!/usr/bin/env bash
# =====================================================================================================
# Rebuild everything from fixed_data/: the plant register, the GloFAS hydro, both scenarios, the two
# capacity expansion runs with their reports, and the input analysis pages.
#
#     bash src/tools/rebuild_all.sh                 with the active environment's python
#     PYTHON=/path/to/python bash src/tools/rebuild_all.sh
#
# The downloads (download_glofas_cambodia.py, download_era5_cutouts.py) and extract_fixed_data.py
# are not run: they fetch or cut data that is already in fixed_data/.
# =====================================================================================================
set -euo pipefail

cd "$(dirname "$0")/../.."
PYTHON="${PYTHON:-python}"
export PYTHONIOENCODING=utf-8

step() { echo; echo "== $1"; }

step "generator register";            "$PYTHON" src/tools/build_plant_register.py
step "GloFAS hydro (2013)";           "$PYTHON" src/tools/glofas_hydro.py
step "scenarios";                     "$PYTHON" src/tools/build_scenarios.py --force
step "capacity expansion: baseline";  "$PYTHON" run_model.py scenario_data/baseline
step "capacity expansion: PDP";       "$PYTHON" run_model.py scenario_data/pdp_scenario4
step "maps";                          "$PYTHON" src/tools/input_maps.py
step "cascades map";                  "$PYTHON" src/tools/hydro_cascades_map.py
step "hydro basin page";              "$PYTHON" src/tools/hydro_basin_report.py
step "input page";                    "$PYTHON" src/tools/input_report.py

echo
echo "Done. Open input_analysis/inputs.html and results/<scenario>/report.html."
