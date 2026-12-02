"""Download ERA5 weather for Cambodia, one atlite cutout per year.

Every cutout matches the 2013 one the model was built from (fixed_data/raw/era5/cambodia-2013-era5.nc):

    area        x 102.0 to 108.0 E, y 9.6 to 15.0 N
    grid        0.3 degrees
    features    wind, influx (solar), temperature, height, runoff - atlite's ERA5 defaults

so the same code turns any year into hourly solar and wind profiles and monthly runoff shares.

Run (env pypsa_eskom, which has atlite and cdsapi; needs a CDS key in ~/.cdsapirc):

    python src/tools/download_era5_cutouts.py                  every year 1995-2025 except 2013
    python src/tools/download_era5_cutouts.py 2020 2021        only these years

A year whose file is already there is skipped, so the script can be stopped and run again.
Years are fetched newest first, so the recent decade is ready soonest.

Output: fixed_data/raw/era5/cambodia-<year>-era5.nc, about 125 MB each.
Licence: ERA5 is Copernicus Climate Change Service data; cite C3S when it is shared.
"""

import logging
import gc
import shutil
import sys
import time
import traceback
from pathlib import Path

import atlite

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "fixed_data" / "raw" / "era5"

FIRST_YEAR = 1995
LAST_YEAR = 2025
HELD_ALREADY = [2013]

# the 2013 cutout's area and grid
X_RANGE = slice(102.0, 108.0)
Y_RANGE = slice(9.6, 15.0)
GRID_STEP = 0.3


def cutout_path(year):
    return OUTPUT / f"cambodia-{year}-era5.nc"


def temporary_folder(year):
    """Where atlite keeps the monthly downloads of one year until the cutout is written.

    Given its own folder, atlite does not try to delete it. Left to itself it deletes the system
    temporary folder at the end, which fails on Windows while a downloaded file is still open, and
    that error then hides whatever really happened. This script deletes the folder itself.
    """
    return OUTPUT / "download_tmp" / str(year)


def download_year(year):
    """Prepare one year's cutout. atlite writes the file only once every request has arrived."""
    cutout = atlite.Cutout(
        path=str(cutout_path(year)),
        module="era5",
        x=X_RANGE,
        y=Y_RANGE,
        dx=GRID_STEP,
        dy=GRID_STEP,
        time=str(year),
    )
    folder = temporary_folder(year)
    folder.mkdir(parents=True, exist_ok=True)
    # One CDS request per month: a whole year in one request is over the CDS size limit.
    # NetCDF, not atlite's default GRIB: reading GRIB needs the ecCodes library, which none of the
    # conda environments here can load. Cambodia is small, so a month of NetCDF is within the limit.
    cutout.prepare(monthly_requests=True, concurrent_requests=True, data_format="netcdf",
                   tmpdir=str(folder))
    cutout.data.close()


def remove_temporary_folder(year):
    """Delete a finished year's monthly downloads; anything Windows still holds open is left."""
    gc.collect()                                   # release xarray's file handles first
    shutil.rmtree(temporary_folder(year), ignore_errors=True)


def years_to_fetch(arguments):
    if arguments:
        return [int(argument) for argument in arguments]
    every_year = range(LAST_YEAR, FIRST_YEAR - 1, -1)          # newest first
    return [year for year in every_year if year not in HELD_ALREADY]


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    # atlite and cdsapi report every request; keep only warnings from them
    logging.getLogger("atlite").setLevel(logging.WARNING)
    logging.getLogger("cdsapi").setLevel(logging.WARNING)
    logging.getLogger("ecmwf").setLevel(logging.WARNING)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    years = years_to_fetch(sys.argv[1:])
    done = []
    failed = []

    for year in years:
        if cutout_path(year).exists():
            print(f"{year}: already there, skipped", flush=True)
            done.append(year)
            continue

        started = time.time()
        print(f"{year}: downloading", flush=True)
        try:
            download_year(year)
        except Exception as error:
            failed.append(year)
            last_line = str(error).strip().splitlines()[-1] if str(error).strip() else repr(error)
            print(f"{year}: FAILED - {last_line}", flush=True)
            traceback.print_exc()                      # the whole error, for the log
            # Until one year has worked, a failure is likely to repeat for every year (a setup
            # problem), so stop rather than queue hundreds of requests. After that, keep going.
            if not done:
                print("Stopping: the first year failed, so the others would most likely fail too.",
                      flush=True)
                break
            continue

        remove_temporary_folder(year)
        minutes = (time.time() - started) / 60
        size_mb = cutout_path(year).stat().st_size / 1e6
        done.append(year)
        print(f"{year}: done in {minutes:.0f} min, {size_mb:.0f} MB", flush=True)

    print(f"\n{len(done)} of {len(years)} years present; failed: {sorted(failed)}", flush=True)


if __name__ == "__main__":
    main()
