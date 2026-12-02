"""Run PyPSA-KH from the command line.

    python run_model.py scenario_data/baseline
    python run_model.py scenario_data/pypsa_kh_inputs.xlsx --name my_case
    python run_model.py scenario_data/baseline --name quick --set time.resolution_hours=4

The first argument is a scenario folder (CSV files) or an Excel workbook. A workbook is first
written to scenario_data/<name>/ as CSV files, and the model reads those.

The results go to results/<name>/: CSV tables, hourly CSV series and report.html.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from pypsa_kh.run import run_model            # noqa: E402
from pypsa_kh.settings import parse_value     # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the PyPSA-KH capacity expansion model.")
    parser.add_argument("source", help="a scenario folder (scenario_data/baseline) or an Excel workbook (.xlsx)")
    parser.add_argument("--name", default=None,
                        help="the run's name: results go to results/<name>/. Default: the folder's or workbook's name.")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="change a setting for this run, e.g. --set time.resolution_hours=4 (may be repeated)")
    parser.add_argument("--no-report", action="store_true", help="do not write report.html")
    chosen = parser.parse_args()

    # ---- settings given on the command line ---------------------------------------------------------
    changes = {}
    for pair in chosen.set:
        if "=" not in pair:
            raise SystemExit(f"--set needs KEY=VALUE, not '{pair}'")
        key, text = pair.split("=", 1)
        changes[key.strip()] = parse_value(text)

    run_model(chosen.source, run_name=chosen.name, changes=changes, write_report=not chosen.no_report)


if __name__ == "__main__":
    main()
