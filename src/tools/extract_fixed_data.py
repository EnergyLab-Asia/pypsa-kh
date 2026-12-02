"""Cut the large shared datasets down to what PyPSA-KH needs, and store the cuts in fixed_data/raw/.

Run once (env pypsa_eskom); it reads from the asean-energy-model repository next to this one:

    python src/tools/extract_fixed_data.py

Writes:

    fixed_data/raw/demand/gegis_ssp2-2.6_cambodia_era5_2013.csv
        PyPSA-Earth's demand for Cambodia: the GEGIS SSP2-RCP2.6 hourly profiles that PyPSA-Earth
        uses (load_options: ssp2-2.6, weather_year 2013), for the prediction years 2030, 2040 and
        2050. MW, one column per year, 8,760 hours. GEGIS hours are UTC; they are kept as UTC here
        and moved to Cambodian time (UTC+7) when the scenario is built.

    fixed_data/raw/glofas/uparea_glofas_v4_0_mekong_box.nc
    fixed_data/raw/glofas/ldd_glofas_v4_0_mekong_box.nc
        GloFAS v4 upstream area and drain direction for a box wide enough to hold every catchment
        that drains into Cambodia (the Sesan, Srepok and Sekong rise in Vietnam and Laos).
"""

from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

ROOT = Path(__file__).resolve().parents[2]
ASEAN_DATA = ROOT.parent / "asean-energy-model" / "data"
RAW = ROOT / "fixed_data" / "raw"

GEGIS_FOLDER = ASEAN_DATA / "data-gis" / "gegis-ssp2-2.6"
GEGIS_YEARS = [2030, 2040, 2050]
WEATHER_YEAR = 2013
COUNTRY_CODE = "KH"

GLOFAS_FOLDER = ASEAN_DATA / "data-gis" / "glofas"
# the box: Cambodia, the 3S basin in Laos and Vietnam, and the Mekong from Pakse down
SOUTH, NORTH = 8.0, 17.5
WEST, EAST = 100.5, 109.5


def extract_demand():
    columns = {}
    for year in GEGIS_YEARS:
        path = GEGIS_FOLDER / str(year) / f"era5_{WEATHER_YEAR}" / "Asia.nc"
        with xr.open_dataset(path) as data:
            demand = data["Electricity demand"].load()
        table = demand.to_pandas().T                     # hours x region codes
        series = table[COUNTRY_CODE].to_numpy(float)
        if series.size != 8760:
            raise RuntimeError(f"GEGIS {year} has {series.size} hours, not 8,760")
        columns[f"mw_{year}"] = np.round(series, 3)
        print(f"GEGIS {year}: {series.sum() / 1e6:,.2f} TWh, peak {series.max():,.0f} MW", flush=True)

    hours = pd.date_range(f"{WEATHER_YEAR}-01-01", periods=8760, freq="h")
    table = pd.DataFrame(columns)
    table.insert(0, "utc_time", hours.strftime("%Y-%m-%d %H:%M"))
    target = RAW / "demand" / f"gegis_ssp2-2.6_cambodia_era5_{WEATHER_YEAR}.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(target, index=False)
    print(f"written {target}", flush=True)


def cut_box(data, latitude, longitude):
    """The box, whichever way the latitudes run."""
    box = data.sel({latitude: slice(NORTH, SOUTH), longitude: slice(WEST, EAST)})
    if box.sizes[latitude] == 0:
        box = data.sel({latitude: slice(SOUTH, NORTH), longitude: slice(WEST, EAST)})
    return box


def extract_glofas_maps():
    for name, latitude, longitude in [("uparea_glofas_v4_0", "latitude", "longitude"),
                                      ("ldd_glofas_v4_0", "lat", "lon")]:
        target = RAW / "glofas" / f"{name}_mekong_box.nc"
        with xr.open_dataset(GLOFAS_FOLDER / f"{name}.nc") as data:
            cut_box(data, latitude, longitude).load().to_netcdf(target)
        print(f"written {target}", flush=True)


def main():
    extract_demand()
    extract_glofas_maps()


if __name__ == "__main__":
    main()
