"""Hydro energy of every Cambodian plant from GloFAS river flow: a simplified inflow model, 2013.

    python src/tools/glofas_hydro.py          (env pypsa_eskom)

For every hydro plant of the register (fixed_data/plants/cambodia_generators.csv) with a known site:

1. The plant is put on the GloFAS river network (the largest river within ~5 km) and its catchment
   is traced: every cell that drains to it.
2. Its daily inflow in 2013 is read from GloFAS v4 (m3/s).
3. Design flow: the flow exceeded on 30% of the days of 2013. A plant is taken to run at full
   output whenever the river carries its design flow or more, and in proportion below it:
       output (share of capacity) = min(1, inflow / design flow)
   so its energy per MW, its capacity factor and its monthly pattern follow from the river alone.
   Heads, turbine curves and reservoir storage are not known for most plants, so they are not used.
4. Every year downloaded (1995-2025) is read too, to show how 2013 compares with other years.
5. The plant's HydroBASINS sub-basin, and the sub-basins upstream of it, give a second measure of
   the catchment area.

Writes fixed_data/hydro/:
    glofas_hydro_2013.csv          one row per plant: site, catchment, flows, design flow, energy per
                                   MW, capacity factor, monthly shares of energy
    glofas_daily_inflow_2013.csv   daily inflow, m3/s, one column per plant
    glofas_monthly_flow.csv        mean flow of every month of every year downloaded, per plant
    glofas_catchments.geojson      the catchment outline of every plant
"""

import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glofas_rivers import Discharge, RiverNetwork  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REGISTER = ROOT / "fixed_data" / "plants" / "cambodia_generators.csv"
HYDROBASINS = ROOT / "fixed_data" / "raw" / "hydrobasins" / "hydrobasin_L6_SE-ASIA.shp"
OUTPUT = ROOT / "fixed_data" / "hydro"

WEATHER_YEAR = 2013
DESIGN_EXCEEDANCE = 0.30          # design flow: exceeded on 30% of the days
HOURS_PER_DAY = 24


def hydro_plants():
    """Cambodian hydro plants with an exact site, whatever their status, except cancelled ones."""
    register = pd.read_csv(REGISTER)
    hydro = register[(register["carrier"] == "hydro") & (register["location"] == "exact")].copy()
    hydro = hydro[~hydro["status"].astype(str).str.startswith("cancelled")]
    return hydro.reset_index(drop=True)


class SubBasins:
    """HydroBASINS level 6: the sub-basin a plant is in, and the sub-basins upstream of it."""

    def __init__(self):
        self.basins = gpd.read_file(HYDROBASINS).to_crs(4326)
        self.upstream = {}
        for _, basin in self.basins.iterrows():
            self.upstream.setdefault(int(basin["TO_BAS"]), []).append(int(basin["SUB_BAS"]))

    def at(self, lat, lon):
        from shapely.geometry import Point
        hit = self.basins[self.basins.contains(Point(lon, lat))]
        return hit.iloc[0] if len(hit) else None

    def upstream_of(self, basin_id):
        found = [basin_id]
        index = 0
        while index < len(found):
            found.extend(self.upstream.get(found[index], []))
            index += 1
        return found

    def area_of(self, basin_ids):
        return float(self.basins[self.basins["SUB_BAS"].isin(basin_ids)]["SUB_AREA"].sum())


def energy_from_flow(flow, design_flow):
    """Daily energy per MW installed, MWh: full output at the design flow or more."""
    share = np.minimum(1.0, flow / design_flow)
    return share * HOURS_PER_DAY


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    network = RiverNetwork()
    discharge = Discharge()
    sub_basins = SubBasins()
    years = discharge.years()
    if WEATHER_YEAR not in years:
        raise SystemExit(f"GloFAS {WEATHER_YEAR} is not downloaded yet (fixed_data/raw/glofas/discharge/).")
    print(f"GloFAS years held: {years[0]}-{years[-1]} ({len(years)})", flush=True)

    plants = hydro_plants()
    rows = []
    daily_columns = {}
    monthly_rows = []
    outlines = []
    for _, plant in plants.iterrows():
        cell = network.snap(plant["latitude"], plant["longitude"])
        position = network.position(cell)
        catchment = network.catchment(cell)

        flow_2013 = discharge.daily(WEATHER_YEAR, position)
        design_flow = float(np.quantile(flow_2013, 1 - DESIGN_EXCEEDANCE))
        daily_energy = pd.Series(energy_from_flow(flow_2013.to_numpy(), design_flow), index=flow_2013.index)
        mwh_per_mw = float(daily_energy.sum())
        monthly_energy = daily_energy.groupby(daily_energy.index.month).sum()
        shares = (monthly_energy / mwh_per_mw).reindex(range(1, 13), fill_value=0.0)

        # every year downloaded: monthly mean flow, for comparison with 2013
        annual_means = {}
        for year in years:
            flow = discharge.daily(year, position)
            annual_means[year] = float(flow.mean())
            for month, mean in flow.groupby(flow.index.month).mean().items():
                monthly_rows.append({"plant": plant["plant"], "year": year, "month": month,
                                     "mean_flow_m3s": round(float(mean), 2)})
        long_term_mean = float(np.mean(list(annual_means.values())))
        rank = sorted(annual_means.values()).index(annual_means[WEATHER_YEAR]) + 1

        basin = sub_basins.at(plant["latitude"], plant["longitude"])
        if basin is not None:
            upstream_ids = sub_basins.upstream_of(int(basin["SUB_BAS"]))
            basin_fields = {
                "hydrobasin_id": int(basin["SUB_BAS"]),
                "hydrobasin_name": basin["SUB_NAME"],
                "major_basin": basin["MAJ_NAME"],
                "hydrobasins_upstream": len(upstream_ids),
                "hydrobasins_area_km2": round(sub_basins.area_of(upstream_ids)),
            }
        else:
            basin_fields = {"hydrobasin_id": None, "hydrobasin_name": None, "major_basin": None,
                            "hydrobasins_upstream": 0, "hydrobasins_area_km2": np.nan}

        row = {
            "plant": plant["plant"],
            "status": plant["status"],
            "mw": plant["mw"],
            "pdp_mw": plant["pdp_mw"],
            "pdp_year": plant["pdp_year"],
            "latitude": plant["latitude"],
            "longitude": plant["longitude"],
            "river_latitude": position[0],
            "river_longitude": position[1],
            "upstream_area_km2": round(float(network.area_km2[cell])),
            "catchment_cells": len(catchment),
            **basin_fields,
            "mean_flow_2013_m3s": round(float(flow_2013.mean()), 2),
            "min_flow_2013_m3s": round(float(flow_2013.min()), 2),
            "max_flow_2013_m3s": round(float(flow_2013.max()), 2),
            "design_flow_m3s": round(design_flow, 2),
            "long_term_mean_flow_m3s": round(long_term_mean, 2),
            "years_compared": f"{years[0]}-{years[-1]}",
            "flow_2013_vs_long_term": round(annual_means[WEATHER_YEAR] / long_term_mean, 3),
            "rank_2013_driest_first": f"{rank} of {len(years)}",
            "mwh_per_mw_2013": round(mwh_per_mw, 1),
            "capacity_factor_2013": round(mwh_per_mw / (len(flow_2013) * HOURS_PER_DAY), 3),
        }
        for month in range(1, 13):
            row[f"share_{month:02d}"] = round(float(shares[month]), 5)
        rows.append(row)
        daily_columns[plant["plant"]] = flow_2013.round(2).to_numpy()
        outlines.append({"plant": plant["plant"], "upstream_area_km2": row["upstream_area_km2"],
                         "geometry": network.catchment_outline(catchment)})
        print(f"{plant['plant']:<45} {row['upstream_area_km2']:>9,} km2   CF 2013 {row['capacity_factor_2013']:.2f}"
              f"   2013/mean {row['flow_2013_vs_long_term']:.2f}", flush=True)

    table = pd.DataFrame(rows)
    table.to_csv(OUTPUT / "glofas_hydro_2013.csv", index=False)

    days = pd.date_range(f"{WEATHER_YEAR}-01-01", periods=len(next(iter(daily_columns.values()))), freq="D")
    daily = pd.DataFrame(daily_columns, index=days)
    daily.index.name = "date"
    daily.to_csv(OUTPUT / "glofas_daily_inflow_2013.csv")
    pd.DataFrame(monthly_rows).to_csv(OUTPUT / "glofas_monthly_flow.csv", index=False)
    gpd.GeoDataFrame(outlines, crs=4326).to_file(OUTPUT / "glofas_catchments.geojson", driver="GeoJSON")

    operating = table[table["status"] == "operating"]
    weighted = (operating["capacity_factor_2013"] * operating["mw"]).sum() / operating["mw"].sum()
    print(f"\n{len(table)} plants. Operating fleet ({operating['mw'].sum():,.0f} MW): capacity factor "
          f"{weighted:.2f} in 2013 (EIA national figure, 2021-2023: 0.47).")
    print(f"written {OUTPUT}")


if __name__ == "__main__":
    main()
