"""A basin analysis of every Cambodian hydro plant, from GloFAS: one self-contained HTML page.

    python src/tools/hydro_basin_report.py          (env pypsa_eskom; run glofas_hydro.py first)

Writes input_analysis/hydro_basins.html. Pick a plant to see:

    the catchment       every GloFAS cell draining to the plant, the plant, and the path its water
                        takes to the Mekong or the sea
    the facts           upstream area (GloFAS, and HydroBASINS as a check), flows, design flow,
                        capacity factor, how 2013 ranks among the years downloaded, and how the
                        model uses the plant
    daily inflow 2013   with the design flow
    monthly flow        2013 against the lowest, mean and highest of every year downloaded
    flow duration       2013, with the design flow (exceeded on 30% of the days)
    annual flow         every year downloaded, 2013 marked
    monthly energy      what the model gets from the plant in 2013, GWh per month

The page carries its own copy of Plotly, so it opens without a network connection.
"""

import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from plotly.offline import get_plotlyjs

sys.path.insert(0, str(Path(__file__).resolve().parent))
from glofas_rivers import RiverNetwork  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
HYDRO = ROOT / "fixed_data" / "hydro"
PROVINCES = ROOT / "fixed_data" / "raw" / "boundaries" / "gadm41_KHM.gpkg"
MODEL_HYDRO = ROOT / "scenario_data" / "baseline" / "inputs" / "hydro_plants.csv"
OUTPUT = ROOT / "input_analysis" / "hydro_basins.html"

WEATHER_YEAR = 2013


def outline_coordinates(geometry):
    """A (multi)polygon as lists of [lon...] and [lat...] separated by nulls, for one Plotly trace."""
    lons, lats = [], []
    polygons = getattr(geometry, "geoms", [geometry])
    for polygon in polygons:
        xs, ys = polygon.exterior.xy
        lons.extend([round(x, 4) for x in xs] + [None])
        lats.extend([round(y, 4) for y in ys] + [None])
    return lons, lats


def plant_records():
    facts = pd.read_csv(HYDRO / "glofas_hydro_2013.csv")
    daily = pd.read_csv(HYDRO / "glofas_daily_inflow_2013.csv", parse_dates=["date"])
    monthly = pd.read_csv(HYDRO / "glofas_monthly_flow.csv")
    catchments = gpd.read_file(HYDRO / "glofas_catchments.geojson").set_index("plant")
    model = pd.read_csv(MODEL_HYDRO)
    network = RiverNetwork()

    records = []
    for _, plant in facts.iterrows():
        name = plant["plant"]
        cell = network.cell_of(plant["river_latitude"], plant["river_longitude"])
        path, (ending, end_cell) = network.trace(cell)
        path_cells = path + [end_cell]
        path_lats = [network.position(c)[0] for c in path_cells]
        path_lons = [network.position(c)[1] for c in path_cells]
        catchment_lons, catchment_lats = outline_coordinates(catchments.at[name, "geometry"])

        flow = daily[name].to_numpy()
        flow_sorted = np.sort(flow)[::-1]
        exceedance = np.arange(1, len(flow_sorted) + 1) / len(flow_sorted) * 100

        months = monthly[monthly["plant"] == name]
        by_month = months.groupby("month")["mean_flow_m3s"]
        this_year = months[months["year"] == WEATHER_YEAR].set_index("month")["mean_flow_m3s"]
        annual = months.groupby("year")["mean_flow_m3s"].mean()

        uses = model[model["monthly_profile"] == name]
        model_rows = [{"plant": row["plant"], "mw": row["p_nom_mw"], "year": row["commissioning_year"],
                       "gwh": row["annual_gwh"], "active": bool(row["active"]), "kind": row["kind"]}
                      for _, row in uses.iterrows()]
        model_mw = sum(row["mw"] for row in model_rows if row["active"]) or (plant["pdp_mw"] if not pd.isna(plant["pdp_mw"])
                                                                            else plant["mw"])
        shares = [plant[f"share_{m:02d}"] for m in range(1, 13)]
        monthly_gwh = [round(share * plant["mwh_per_mw_2013"] * model_mw / 1000, 2) for share in shares]

        records.append({
            "name": name,
            "in_model": any(row["active"] for row in model_rows),
            "facts": {
                "Status": plant["status"],
                "Capacity (plant list)": f"{plant['mw']:,.1f} MW" if not pd.isna(plant["mw"]) else "-",
                "In the PDP": (f"{plant['pdp_mw']:,.0f} MW from {int(plant['pdp_year'])}" if not pd.isna(plant["pdp_mw"])
                               else "no"),
                "Site": f"{plant['latitude']:.4f} N, {plant['longitude']:.4f} E",
                "On the GloFAS river at": f"{plant['river_latitude']:.3f} N, {plant['river_longitude']:.3f} E",
                "Upstream area, GloFAS": f"{plant['upstream_area_km2']:,.0f} km²",
                "HydroBASINS sub-basin": (f"{plant['hydrobasin_name']} ({plant['major_basin']})"
                                          if isinstance(plant["hydrobasin_name"], str) else "-"),
                "HydroBASINS area, this sub-basin and those upstream": (
                    f"{plant['hydrobasins_area_km2']:,.0f} km² ({int(plant['hydrobasins_upstream'])} sub-basins)"
                    if not pd.isna(plant["hydrobasins_area_km2"]) else "-"),
                "Where the water goes": {"mekong": "the Mekong main stem", "outlet": "the sea (or a pit)",
                                         "edge": "out of the mapped area"}[ending],
                "Mean flow 2013": f"{plant['mean_flow_2013_m3s']:,.1f} m³/s",
                f"Mean flow {plant['years_compared']}": f"{plant['long_term_mean_flow_m3s']:,.1f} m³/s",
                "2013 against the mean": f"{plant['flow_2013_vs_long_term']:.2f} (rank {plant['rank_2013_driest_first']}, driest first)",
                "Lowest / highest day 2013": f"{plant['min_flow_2013_m3s']:,.1f} / {plant['max_flow_2013_m3s']:,.0f} m³/s",
                "Design flow (exceeded 30% of 2013)": f"{plant['design_flow_m3s']:,.1f} m³/s",
                "Energy per MW, 2013": f"{plant['mwh_per_mw_2013']:,.0f} MWh",
                "Capacity factor, 2013": f"{plant['capacity_factor_2013']:.2f}",
            },
            "model_rows": model_rows,
            "map": {"catchment_lon": catchment_lons, "catchment_lat": catchment_lats,
                    "path_lon": path_lons, "path_lat": path_lats,
                    "plant": [plant["longitude"], plant["latitude"]]},
            "daily": {"date": daily["date"].dt.strftime("%Y-%m-%d").tolist(), "flow": [round(v, 2) for v in flow]},
            "design_flow": plant["design_flow_m3s"],
            "monthly": {"min": by_month.min().round(2).tolist(), "mean": by_month.mean().round(2).tolist(),
                        "max": by_month.max().round(2).tolist(),
                        "this_year": this_year.reindex(range(1, 13)).round(2).tolist()},
            "duration": {"exceedance": [round(v, 2) for v in exceedance], "flow": [round(v, 2) for v in flow_sorted]},
            "annual": {"year": annual.index.tolist(), "flow": annual.round(2).tolist()},
            "energy": {"mw": model_mw, "gwh": monthly_gwh},
        })
    records.sort(key=lambda r: (not r["in_model"], -(r["energy"]["mw"] or 0)))
    return records


def cambodia_outline():
    shape = gpd.read_file(PROVINCES, layer="ADM_ADM_0").to_crs(4326).geometry.iloc[0].simplify(0.01)
    lons, lats = outline_coordinates(shape)
    return {"lon": lons, "lat": lats}


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>PyPSA-KH: hydro basins (GloFAS)</title>
<script>__PLOTLY__</script>
<style>
  body { font-family: Calibri, Carlito, Arial, sans-serif; margin: 0; color: #000; }
  header { padding: 14px 22px 8px 22px; border-bottom: 1px solid #ddd; }
  h1 { color: #1F497D; font-size: 22px; margin: 0 0 4px 0; }
  .sub { font-size: 14px; max-width: 1100px; }
  .layout { display: grid; grid-template-columns: 290px 1fr; }
  nav { border-right: 1px solid #ddd; height: calc(100vh - 110px); overflow-y: auto; font-size: 13px; }
  nav input { width: 92%; margin: 8px; padding: 4px; }
  nav div.item { padding: 4px 10px; cursor: pointer; }
  nav div.item:hover { background: #EEF1FA; }
  nav div.item.on { background: #D2DBE5; font-weight: bold; }
  nav div.group { padding: 8px 10px 2px 10px; color: #1F497D; font-weight: bold; }
  main { padding: 10px 18px; height: calc(100vh - 110px); overflow-y: auto; }
  h2 { color: #1F497D; font-size: 18px; margin: 6px 0; }
  .row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  table { border-collapse: collapse; font-size: 13px; }
  td { padding: 2px 8px; border-bottom: 1px solid #eee; vertical-align: top; }
  td:first-child { color: #555; }
  .chart { height: 300px; }
  .note { font-size: 12px; color: #555; margin: 8px 0; max-width: 1100px; }
</style></head>
<body>
<header>
  <h1>Hydro basins of Cambodia's hydro plants (GloFAS v4)</h1>
  <div class="sub">Each plant is put on the GloFAS river network and its catchment traced. The model uses only
  the 2013 river flow: a plant runs at full output whenever the river carries its design flow (the flow exceeded
  on 30% of the days of 2013), and in proportion below. The other years are shown to place 2013.</div>
</header>
<div class="layout">
  <nav><input id="find" placeholder="Find a plant..."><div id="list"></div></nav>
  <main>
    <h2 id="title"></h2>
    <div class="row">
      <div><div id="map" class="chart" style="height:380px"></div></div>
      <div><table id="facts"></table><div id="uses" class="note"></div></div>
    </div>
    <div class="row">
      <div id="daily" class="chart"></div>
      <div id="monthly" class="chart"></div>
    </div>
    <div class="row">
      <div id="duration" class="chart"></div>
      <div id="annual" class="chart"></div>
    </div>
    <div class="row">
      <div id="energy" class="chart"></div>
      <div class="note">Sources: GloFAS v4.0 consolidated reanalysis, daily mean river discharge (Copernicus
      Emergency Management Service), fixed_data/raw/glofas/; HydroBASINS level 6 sub-basins,
      fixed_data/raw/hydrobasins/; plants: fixed_data/plants/cambodia_generators.csv (GEM, WRI / ODC, PDP).
      Made by src/tools/glofas_hydro.py and src/tools/hydro_basin_report.py. A plant is put on the largest
      river within about 5 km of its coordinates; where the upstream area looks too large for the plant, it
      has been moved onto a bigger river beside it. GloFAS fits large rivers well and can miss volume on
      small upland catchments.</div>
    </div>
  </main>
</div>
<script>
const PLANTS = __PLANTS__;
const CAMBODIA = __CAMBODIA__;
const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const LAYOUT = {margin: {l: 55, r: 15, t: 34, b: 40}, font: {family: "Calibri, Arial", size: 12},
                plot_bgcolor: "white", paper_bgcolor: "white", showlegend: true,
                legend: {orientation: "h", y: -0.18}};
const CONFIG = {displaylogo: false, responsive: true};
const INFLOW = "#4BACC6", REFERENCE = "#1F497D", HYDRO = "#1BAF7A", BAND = "#D2DBE5";

function title(text) { return {text: text, font: {color: REFERENCE, size: 14}, x: 0, xanchor: "left"}; }

function list(filter) {
  const box = document.getElementById("list");
  box.innerHTML = "";
  let group = null;
  PLANTS.forEach((p, i) => {
    if (filter && !p.name.toLowerCase().includes(filter.toLowerCase())) return;
    const g = p.in_model ? "In the model" : "Listed only (not in the plan)";
    if (g !== group) { group = g; const d = document.createElement("div"); d.className = "group";
                       d.textContent = g; box.appendChild(d); }
    const d = document.createElement("div");
    d.className = "item"; d.id = "item" + i;
    d.textContent = p.name + (p.energy.mw ? "  (" + Math.round(p.energy.mw) + " MW)" : "");
    d.onclick = () => show(i);
    box.appendChild(d);
  });
}

function show(i) {
  const p = PLANTS[i];
  document.querySelectorAll("nav div.item").forEach(d => d.classList.remove("on"));
  const item = document.getElementById("item" + i); if (item) item.classList.add("on");
  document.getElementById("title").textContent = p.name;
  document.getElementById("facts").innerHTML = Object.entries(p.facts)
    .map(([k, v]) => "<tr><td>" + k + "</td><td>" + v + "</td></tr>").join("");
  document.getElementById("uses").innerHTML = p.model_rows.length
    ? "<b>In the model:</b> " + p.model_rows.map(r => r.plant + " (" + r.mw + " MW" + (r.year ? ", from " + r.year : "")
        + ", " + r.gwh.toLocaleString() + " GWh a year, " + r.kind.replace("_", " ") + (r.active ? "" : ", listed only") + ")").join("; ")
    : "Not in the model's tables.";

  const m = p.map;
  Plotly.react("map", [
    {x: CAMBODIA.lon, y: CAMBODIA.lat, mode: "lines", line: {color: "#000", width: 1}, name: "Cambodia", hoverinfo: "skip"},
    {x: m.catchment_lon, y: m.catchment_lat, mode: "lines", fill: "toself", fillcolor: "rgba(75,172,198,0.25)",
     line: {color: INFLOW, width: 1}, name: "Catchment (GloFAS)", hoverinfo: "skip"},
    {x: m.path_lon, y: m.path_lat, mode: "lines", line: {color: REFERENCE, width: 2}, name: "Path of its water"},
    {x: [m.plant[0]], y: [m.plant[1]], mode: "markers", marker: {color: HYDRO, size: 11, line: {color: "#fff", width: 1}},
     name: "Plant"}],
    Object.assign({}, LAYOUT, {title: title("Catchment and the path to the Mekong or the sea"),
      xaxis: {title: "Longitude (°E)", scaleanchor: "y", scaleratio: 1.02, showgrid: false},
      yaxis: {title: "Latitude (°N)", showgrid: false}}), CONFIG);

  Plotly.react("daily", [
    {x: p.daily.date, y: p.daily.flow, mode: "lines", line: {color: INFLOW, width: 1.5}, name: "Inflow 2013"},
    {x: [p.daily.date[0], p.daily.date[p.daily.date.length - 1]], y: [p.design_flow, p.design_flow], mode: "lines",
     line: {color: REFERENCE, width: 1.25}, name: "Design flow"}],
    Object.assign({}, LAYOUT, {title: title("Daily inflow, 2013"), yaxis: {title: "Inflow (m³/s)", rangemode: "tozero"}}), CONFIG);

  const mo = p.monthly;
  Plotly.react("monthly", [
    {x: MONTHS, y: mo.max, mode: "lines", line: {width: 0}, showlegend: false, hoverinfo: "skip"},
    {x: MONTHS, y: mo.min, mode: "lines", fill: "tonexty", fillcolor: BAND, line: {width: 0}, name: "Lowest to highest year"},
    {x: MONTHS, y: mo.mean, mode: "lines", line: {color: REFERENCE, width: 1.25}, name: "Mean of the years"},
    {x: MONTHS, y: mo.this_year, mode: "lines+markers", line: {color: INFLOW, width: 2}, name: "2013"}],
    Object.assign({}, LAYOUT, {title: title("Monthly mean flow: 2013 against every year downloaded"),
                               yaxis: {title: "Mean flow (m³/s)", rangemode: "tozero"}}), CONFIG);

  Plotly.react("duration", [
    {x: p.duration.exceedance, y: p.duration.flow, mode: "lines", line: {color: INFLOW, width: 2}, name: "2013"},
    {x: [30], y: [p.design_flow], mode: "markers", marker: {color: REFERENCE, size: 9}, name: "Design flow (30%)"}],
    Object.assign({}, LAYOUT, {title: title("Flow duration, 2013"), xaxis: {title: "Share of days the flow is exceeded (%)"},
                               yaxis: {title: "Inflow (m³/s)", type: "log"}}), CONFIG);

  Plotly.react("annual", [
    {x: p.annual.year, y: p.annual.flow, type: "bar",
     marker: {color: p.annual.year.map(y => y === 2013 ? INFLOW : "#B9C9DA")}, name: "Mean flow of the year"}],
    Object.assign({}, LAYOUT, {title: title("Mean flow of each year (2013 highlighted)"),
                               yaxis: {title: "Mean flow (m³/s)"}, showlegend: false}), CONFIG);

  Plotly.react("energy", [
    {x: MONTHS, y: p.energy.gwh, type: "bar", marker: {color: HYDRO}, name: "Energy"}],
    Object.assign({}, LAYOUT, {title: title("Energy the model gets, 2013 (" + Math.round(p.energy.mw) + " MW)"),
                               yaxis: {title: "Energy (GWh)"}, showlegend: false}), CONFIG);
}

document.getElementById("find").oninput = e => list(e.target.value);
list("");
show(0);
</script>
</body></html>
"""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    records = plant_records()
    page = (PAGE.replace("__PLOTLY__", get_plotlyjs())
                .replace("__PLANTS__", json.dumps(records, default=float))
                .replace("__CAMBODIA__", json.dumps(cambodia_outline())))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(page, encoding="utf-8")
    print(f"{len(records)} plants; written {OUTPUT} ({OUTPUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
