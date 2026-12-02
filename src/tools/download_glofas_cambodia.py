"""Download GloFAS v4 daily river discharge for Cambodia, one NetCDF per year, 1995-2025.

GloFAS gives the discharge of every river cell on a 0.05 degree grid, already routed through the
basin: the value at a dam's cell is the flow arriving at the dam, whatever lies upstream. So a box
round Cambodia's dams is enough, even for the rivers that rise in Laos and Vietnam (Sesan, Srepok,
Sekong).

The request is the one asean-energy-model/src_glofas uses for Laos (GloFAS v4.0, LISFLOOD,
consolidated, daily mean discharge), with a Cambodian box.

Run (env pypsa_eskom; the ECMWF key in ~/.cdsapirc is used, pointed at the EWDS service):

    python src/tools/download_glofas_cambodia.py              every year 1995-2025
    python src/tools/download_glofas_cambodia.py 2013 2024    only these years

A year already held in full is skipped, so the script can be stopped and run again.
It also cuts the static GloFAS maps (upstream area, drain direction) to the same box, from the
global copies in asean-energy-model.

Output: fixed_data/raw/glofas/
    discharge/glofas_dis24_<year>.nc       daily discharge, m3/s
    uparea_glofas_v4_0_cambodia.nc         upstream area of each cell, m2
    ldd_glofas_v4_0_cambodia.nc            local drain direction
Licence: Copernicus Emergency Management Service (CEMS) data; cite GloFAS v4 when it is shared.
"""

import sys
import time
from pathlib import Path

import cdsapi
import xarray as xr

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "fixed_data" / "raw" / "glofas"
DISCHARGE = OUTPUT / "discharge"
GLOBAL_MAPS = ROOT.parent / "asean-energy-model" / "data" / "data-gis" / "glofas"

FIRST_YEAR = 1995
LAST_YEAR = 2025

# N, W, S, E, on the 0.05 degree grid: Cambodia with a margin (the same box as the ERA5 cutouts)
AREA = [15.00, 102.00, 9.50, 108.00]

EWDS_URL = "https://ewds.climate.copernicus.eu/api"
DATASET = "cems-glofas-historical"
REQUEST = {
    "system_version": ["version_4_0"],
    "hydrological_model": ["lisflood"],
    "product_type": ["consolidated"],
    "timespan": ["time_mean"],
    "variable": ["average_river_discharge_in_the_last_24_hours"],
    "month": [f"{month:02d}" for month in range(1, 13)],
    "day": [f"{day:02d}" for day in range(1, 32)],
    "data_format": "netcdf",          # not GRIB: no environment here can load ecCodes
    "download_format": "unarchived",
    "area": AREA,
}


def ecmwf_key():
    """The ECMWF key from ~/.cdsapirc (the same key serves the CDS and the EWDS)."""
    config = Path.home() / ".cdsapirc"
    for line in config.read_text().splitlines():
        if line.strip().startswith("key:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit(f"{config} has no 'key:' line.")


def discharge_path(year):
    return DISCHARGE / f"glofas_dis24_{year}.nc"


def holds_full_year(path):
    """True if the file opens and covers the year: 360 days or more, as the newest year can be
    a day or two short (2025 ends on 30 December)."""
    if not path.exists():
        return False
    try:
        with xr.open_dataset(path) as data:
            time_dimension = [name for name in data.dims if "time" in name][0]
            return data.sizes[time_dimension] >= 360
    except Exception:
        return False


def download_year(client, year):
    target = discharge_path(year)
    partial = target.with_suffix(".part")         # never leave a half-written .nc behind
    client.retrieve(DATASET, {**REQUEST, "year": [str(year)]}, str(partial))
    partial.replace(target)
    if not holds_full_year(target):
        raise RuntimeError(f"{target.name} downloaded but does not hold a full year")


def cut_static_maps():
    """Upstream area and drain direction, cut from the global GloFAS maps to the same box."""
    north, west, south, east = AREA
    for name in ["uparea_glofas_v4_0", "ldd_glofas_v4_0"]:
        target = OUTPUT / f"{name}_cambodia.nc"
        if target.exists():
            continue
        with xr.open_dataset(GLOBAL_MAPS / f"{name}.nc") as data:
            latitude = "latitude" if "latitude" in data.dims else "lat"
            longitude = "longitude" if "longitude" in data.dims else "lon"
            # GloFAS latitudes run north to south
            box = data.sel({latitude: slice(north, south), longitude: slice(west, east)})
            box.load().to_netcdf(target)
        print(f"cut {target.name}", flush=True)


def main():
    DISCHARGE.mkdir(parents=True, exist_ok=True)
    cut_static_maps()

    if sys.argv[1:]:
        years = [int(argument) for argument in sys.argv[1:]]
    else:
        years = list(range(LAST_YEAR, FIRST_YEAR - 1, -1))      # newest first

    client = cdsapi.Client(url=EWDS_URL, key=ecmwf_key(), quiet=True)
    done = []
    failed = []
    for year in years:
        if holds_full_year(discharge_path(year)):
            print(f"{year}: already there, skipped", flush=True)
            done.append(year)
            continue
        started = time.time()
        print(f"{year}: downloading", flush=True)
        try:
            download_year(client, year)
        except Exception as error:                 # keep going; a rerun picks up the gaps
            failed.append(year)
            print(f"{year}: FAILED - {str(error).strip().splitlines()[-1]}", flush=True)
            if not done:
                print("Stopping: the first year failed, so the others would most likely fail too.",
                      flush=True)
                break
            continue
        minutes = (time.time() - started) / 60
        size_mb = discharge_path(year).stat().st_size / 1e6
        done.append(year)
        print(f"{year}: done in {minutes:.0f} min, {size_mb:.0f} MB", flush=True)

    print(f"\n{len(done)} of {len(years)} years present; failed: {sorted(failed)}", flush=True)


if __name__ == "__main__":
    main()
