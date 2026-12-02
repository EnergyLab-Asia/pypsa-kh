"""One self-contained HTML page to inspect every input of PyPSA-KH.

    python src/tools/input_report.py          (env pypsa_eskom; after the maps and the basin analysis)

Writes input_analysis/inputs.html: no server, no internet needed (Plotly, the maps and every table
are inside the file). Sections:

    Overview          what the model is, the numbers that matter, links to the other pages
    Maps              renewable resources, installed assets, regions, hydro plants on the rivers
    Generators        the register of every Cambodian plant: filter it, and see MW by technology
                      and status, and what each scenario has in service in each plan year
    Demand            PyPSA-Earth's hourly shape, scaled to the PDP's energy and peak
    Solar and wind    the four 2013 profiles, and the potential the model may build
    Hydro             each plant's 2013 energy from GloFAS, and the fleet's months
    Costs and issues  the cost tables, import prices, and the assumptions
    All input tables  every CSV of both scenarios and of fixed_data that the scenarios use
"""

import base64
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from plotly.offline import get_plotlyjs

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = {"baseline": ROOT / "scenario_data" / "baseline", "pdp_scenario4": ROOT / "scenario_data" / "pdp_scenario4"}
REGISTER = ROOT / "fixed_data" / "plants" / "cambodia_generators.csv"
GLOFAS_HYDRO = ROOT / "fixed_data" / "hydro" / "glofas_hydro_2013.csv"
PYPSA_EARTH = ROOT / "fixed_data" / "raw" / "demand" / "gegis_ssp2-2.6_cambodia_era5_2013.csv"
MAPS = ROOT / "input_analysis" / "maps"
OUTPUT = ROOT / "input_analysis" / "inputs.html"

PLAN_YEARS = [2030, 2035, 2040]
PLANT_TABLES = ["hydro_plants", "dispatchable_plants", "renewable_plants", "storage_plants"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MAP_FILES = [
    ("renewable_resources", "Solar and wind resource"),
    ("installed_assets", "Power plants and grid"),
    ("regions", "Regions of the model"),
    ("hydro_rivers", "Hydro plants on the rivers"),
]
CARRIER_COLOURS = {
    "coal": "#96570F", "hfo": "#E34948", "diesel": "#E34948", "lng": "#EB6834", "biomass": "#008300",
    "hydro": "#1BAF7A", "solar": "#EDA100", "onwind": "#2A78D6", "battery": "#E87BA4",
}


# =====================================================================================================
# Reading
# =====================================================================================================
def scenario_table(scenario, name):
    return pd.read_csv(SCENARIOS[scenario] / "inputs" / f"{name}.csv")


def in_service(scenario):
    """MW in service in each plan year, by carrier, for the active plants of a scenario."""
    rows = []
    for table in PLANT_TABLES:
        plants = scenario_table(scenario, table)
        plants = plants[plants["active"]]
        carriers = plants["carrier"] if "carrier" in plants else pd.Series("hydro", index=plants.index)
        for year in PLAN_YEARS:
            started = plants["commissioning_year"].isna() | (plants["commissioning_year"] <= year)
            ended = plants["decommissioning_year"].notna() & (plants["decommissioning_year"] < year)
            here = plants[started & ~ended]
            for carrier, mw in here.groupby(carriers[here.index])["p_nom_mw"].sum().items():
                rows.append({"year": year, "carrier": carrier, "mw": round(float(mw), 1)})
    return pd.DataFrame(rows)


def demand_series():
    """The model's demand of each plan year: the curve stretched to the PDP's energy and peak."""
    sys.path.insert(0, str(ROOT / "src"))
    from pypsa_kh import demand as demand_tools
    curves = scenario_table("baseline", "demand_curves")
    demands = scenario_table("baseline", "demands").iloc[0]
    targets = scenario_table("baseline", "demand_targets").set_index("year")
    base = curves[demands["curve"]].to_numpy(float)
    series = {}
    for year in PLAN_YEARS:
        target = targets.loc[year]
        series[year] = demand_tools.to_target(base, target["energy_gwh"], target["peak_mw"],
                                              None if pd.isna(target.get("min_mw")) else target["min_mw"])
    return base, series, targets


def daily_stats(values):
    """Daily mean, max and min of an hourly year."""
    days = np.asarray(values, float).reshape(-1, 24)
    return days.mean(axis=1), days.max(axis=1), days.min(axis=1)


def monthly_day(values):
    """Average day (24 hours) of each month of an hourly year (365 days)."""
    index = pd.date_range("2013-01-01", periods=8760, freq="h")
    frame = pd.DataFrame({"v": values, "month": index.month, "hour": index.hour})
    return frame.pivot_table(index="hour", columns="month", values="v", aggfunc="mean")


# =====================================================================================================
# The data the page carries
# =====================================================================================================
def page_data():
    register = pd.read_csv(REGISTER)
    hydro_facts = pd.read_csv(GLOFAS_HYDRO)
    base_curve, plan_demand, targets = demand_series()
    stock = pd.read_csv(PYPSA_EARTH)
    profiles = scenario_table("baseline", "renewable_profiles")
    hydro = scenario_table("baseline", "hydro_plants")
    monthly = scenario_table("baseline", "hydro_monthly").set_index("month")

    # generators: MW by carrier and status
    by_status = register.pivot_table(index="carrier", columns="status", values="mw", aggfunc="sum", fill_value=0)

    # demand
    demand = {}
    for year, values in plan_demand.items():
        mean, high, low = daily_stats(values)
        demand[str(year)] = {"mean": mean.round(1).tolist(), "max": high.round(1).tolist(), "min": low.round(1).tolist()}
    average_day = monthly_day(plan_demand[2030])
    levels = {
        "years": PLAN_YEARS,
        "pdp_energy": [float(targets.loc[y, "energy_gwh"]) / 1000 for y in PLAN_YEARS],
        "pdp_peak": [float(targets.loc[y, "peak_mw"]) for y in PLAN_YEARS],
        "stock_energy": [stock["mw_2030"].sum() / 1e6, (stock["mw_2030"].sum() + stock["mw_2040"].sum()) / 2e6,
                         stock["mw_2040"].sum() / 1e6],
        "stock_peak": [stock["mw_2030"].max(), (stock["mw_2030"].max() + stock["mw_2040"].max()) / 2,
                       stock["mw_2040"].max()],
    }

    # solar and wind
    profile_columns = [c for c in profiles.columns if c != "hour"]
    index = pd.date_range("2013-01-01", periods=8760, freq="h")
    renewable = {
        "monthly": {c: profiles[c].groupby(index.month).mean().round(3).tolist() for c in profile_columns},
        "day": {c: profiles[c].groupby(index.hour).mean().round(3).tolist() for c in profile_columns},
        "annual_cf": {c: round(float(profiles[c].mean()), 3) for c in profile_columns},
    }

    # hydro: each model plant's energy, and the fleet's months in 2040
    active = hydro[hydro["active"]].copy()
    active["cf"] = active["annual_gwh"] / (active["p_nom_mw"] * 8.76)
    fleet_months = np.zeros(12)
    for _, plant in active.iterrows():
        fleet_months += plant["annual_gwh"] * monthly[plant["monthly_profile"]].to_numpy()
    hydro_data = {
        "plants": active.sort_values("p_nom_mw", ascending=False)[["plant", "p_nom_mw", "annual_gwh", "cf",
                                                                    "commissioning_year"]]
        .assign(cf=lambda d: d["cf"].round(3)).fillna("").to_dict("list"),
        "fleet_months_2040": fleet_months.round(1).tolist(),
    }

    service = {scenario: in_service(scenario).to_dict("list") for scenario in SCENARIOS}
    return {
        "by_status": {"carriers": by_status.index.tolist(), "statuses": by_status.columns.tolist(),
                      "values": by_status.round(1).values.tolist()},
        "service": service,
        "demand": demand,
        "average_day": {str(m): average_day[m].round(1).tolist() for m in average_day.columns},
        "levels": levels,
        "renewable": renewable,
        "hydro": hydro_data,
        "colours": CARRIER_COLOURS,
        "hydro_facts_count": len(hydro_facts),
    }


def table_files():
    """Every CSV the page offers: both scenarios' inputs and sources, and the fixed data they come from."""
    files = []
    for scenario, folder in SCENARIOS.items():
        for path in sorted((folder / "inputs").glob("*.csv")):
            files.append((f"{scenario} / inputs", path.stem, path))
        files.append((f"{scenario} / inputs", "settings", folder / "settings.csv"))
    for path in [REGISTER, GLOFAS_HYDRO, ROOT / "fixed_data" / "hydro" / "glofas_monthly_flow.csv",
                 ROOT / "input_analysis" / "hydro_cascades.csv"]:
        if path.exists():
            files.append(("fixed data and analysis", path.stem, path))
    for path in sorted((ROOT / "fixed_data" / "adb_pdp_2022_2040").glob("*.csv")):
        files.append(("ADB PDP (digitised)", path.stem, path))
    return [{"group": group, "name": name, "csv": path.read_text(encoding="utf-8")} for group, name, path in files]


def map_images():
    images = []
    for stem, title in MAP_FILES:
        path = MAPS / f"{stem}.png"
        if path.exists():
            images.append({"title": title, "src": "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()})
    return images


def overview_rows():
    register = pd.read_csv(REGISTER)
    standing = register[register["status"].isin(["operating", "construction"])]
    targets = scenario_table("baseline", "demand_targets").set_index("year")
    issues = scenario_table("baseline", "issues")
    return {
        "standing_mw": round(float(standing["mw"].sum())),
        "standing_by_carrier": standing.groupby("carrier")["mw"].sum().round(0).to_dict(),
        "plants": int(len(register)),
        "demand_2030": float(targets.loc[2030, "energy_gwh"]),
        "demand_2040": float(targets.loc[2040, "energy_gwh"]),
        "peak_2040": float(targets.loc[2040, "peak_mw"]),
        "issues": issues.to_dict("records"),
    }


# =====================================================================================================
# The page
# =====================================================================================================
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>PyPSA-KH: input data</title>
<script>__PLOTLY__</script>
<style>
 body { font-family: Calibri, Carlito, Arial, sans-serif; margin: 0; color: #000; }
 header { background: #1F497D; color: white; padding: 12px 24px; }
 header h1 { margin: 0; font-size: 22px; } header div { font-size: 14px; opacity: 0.9; }
 nav { position: sticky; top: 0; background: #EEF1FA; padding: 6px 24px; z-index: 5; border-bottom: 1px solid #ccd; }
 nav a { margin-right: 16px; color: #1F497D; text-decoration: none; font-size: 14px; }
 section { padding: 8px 24px 18px 24px; border-bottom: 1px solid #eee; }
 h2 { color: #1F497D; font-size: 19px; margin: 12px 0 6px 0; }
 h3 { color: #1F497D; font-size: 15px; margin: 10px 0 4px 0; }
 p, li { font-size: 14px; max-width: 1100px; }
 .row { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
 .chart { height: 340px; }
 .maps img { width: 100%; border: 1px solid #ddd; }
 .maps { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
 table { border-collapse: collapse; font-size: 12.5px; }
 th { background: #D2DBE5; text-align: left; padding: 3px 6px; position: sticky; top: 0; }
 td { padding: 2px 6px; border-bottom: 1px solid #eee; vertical-align: top; }
 .scroll { max-height: 460px; overflow: auto; border: 1px solid #ddd; }
 .controls { margin: 6px 0; font-size: 13px; } .controls select, .controls input { margin-right: 10px; padding: 2px; }
 .tiles { display: flex; gap: 14px; flex-wrap: wrap; } .tile { border: 1px solid #ccd; padding: 8px 12px; min-width: 170px; }
 .tile b { display: block; font-size: 20px; color: #1F497D; } .tile span { font-size: 12px; color: #555; }
 .note { font-size: 12px; color: #555; }
</style></head><body>
<header><h1>PyPSA-KH: the input data</h1>
<div>Cambodia as one node; plan years 2030, 2035, 2040; one weather year (2013). Built __BUILT__.</div></header>
<nav><a href="#overview">Overview</a><a href="#maps">Maps</a><a href="#generators">Generators</a>
<a href="#demand">Demand</a><a href="#renewables">Solar and wind</a><a href="#hydro">Hydro</a>
<a href="#issues">Assumptions</a><a href="#tables">All input tables</a>
<a href="hydro_basins.html">Hydro basins page &rarr;</a><a href="hydro_cascades.html">Cascades map &rarr;</a></nav>

<section id="overview"><h2>Overview</h2>
<div class="tiles" id="tiles"></div>
<p>Two scenarios are built from the same data. <b>baseline</b>: what stands or is being built, the PDP's hydro and
biomass at their years and the contracted imports are fixed; the model chooses solar, wind, batteries and gas from
2026. <b>pdp_scenario4</b>: every project of the PDP's Table 4 at its year; nothing else may be built.</p>
<p>Other pages in this folder: <a href="hydro_basins.html">the basin analysis of every hydro plant</a> (GloFAS
catchment, flows, design flow, energy) and <a href="hydro_cascades.html">the cascades map</a> (which plants pass water
to which, and where each river system reaches the Mekong).</p></section>

<section id="maps"><h2>Maps</h2><div class="maps" id="mapbox"></div></section>

<section id="generators"><h2>Generators</h2>
<p>Every plant in Cambodia from GEM's Global Integrated Power Tracker (September 2026), the WRI / Open Development
Cambodia list and the PDP's Table 4 (fixed_data/plants/cambodia_generators.csv). "pdp plan" rows are the PDP's
projects with no plant of their own; "wri only" rows are kept for reference and not modelled.</p>
<div class="row"><div id="status_chart" class="chart"></div><div id="service_chart" class="chart"></div></div>
<div class="controls">Technology <select id="g_carrier"></select> Status <select id="g_status"></select>
Find <input id="g_find" size="24"> <span id="g_count" class="note"></span></div>
<div class="scroll"><table id="g_table"></table></div></section>

<section id="demand"><h2>Demand</h2>
<p>The hourly shape is PyPSA-Earth's (GEGIS SSP2-RCP2.6, 2030, weather year 2013, moved to local time). The level
is the PDP's medium case with energy efficiency: PyPSA-Earth's own level is far lower (orange), below what Cambodia
uses today, so only its shape is used.</p>
<div class="row"><div id="levels_chart" class="chart"></div><div id="demand_chart" class="chart"></div></div>
<div class="row"><div id="day_chart" class="chart"></div><div></div></div></section>

<section id="renewables"><h2>Solar and wind</h2>
<p>Hourly output per MW, ERA5 2013, averaged over the sunny or windy cells west and east of the Mekong
(fixed_data/renewable_profiles_2013.csv). Every solar plant follows the profile of its side of the Mekong.</p>
<div class="row"><div id="re_month" class="chart"></div><div id="re_day" class="chart"></div></div>
<h3>What the model may build (candidates, baseline)</h3><div id="cand_table"></div></section>

<section id="hydro"><h2>Hydro</h2>
<p>Each plant's energy is its GloFAS river flow in 2013 against a design flow exceeded on 30% of the days: full
output at the design flow or more, in proportion below. The <a href="hydro_basins.html">basin page</a> shows each
plant's catchment and flows.</p>
<div class="row"><div id="hydro_cf" class="chart"></div><div id="hydro_months" class="chart"></div></div></section>

<section id="issues"><h2>Assumptions and open issues</h2><div id="issue_table"></div>
<h3>Costs</h3><div class="row"><div id="tech_costs"></div><div id="supply"></div></div></section>

<section id="tables"><h2>All input tables</h2>
<div class="controls">Table <select id="t_pick"></select> Find <input id="t_find" size="24">
<button id="t_save">Save as CSV</button> <span id="t_count" class="note"></span></div>
<div class="scroll"><table id="t_table"></table></div></section>

<script>
const DATA = __DATA__;
const FILES = __FILES__;
const MAPS = __MAPS__;
const OVERVIEW = __OVERVIEW__;
const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
const LAYOUT = {margin: {l: 60, r: 15, t: 36, b: 45}, font: {family: "Calibri, Arial", size: 12},
                legend: {orientation: "h", y: -0.2}, plot_bgcolor: "white"};
const CONFIG = {displaylogo: false, responsive: true};
const TITLE = t => ({text: t, font: {color: "#1F497D", size: 14}, x: 0, xanchor: "left"});
const fmt = v => (typeof v === "number") ? v.toLocaleString(undefined, {maximumFractionDigits: 2}) : v;

function parseCsv(text) {
  const rows = []; let row = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) { if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c; }
    else if (c === '"') quoted = true;
    else if (c === ",") { row.push(cell); cell = ""; }
    else if (c === "\\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
    else if (c !== "\\r") cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

function htmlTable(rows, limit) {
  const head = "<tr>" + rows[0].map(h => "<th>" + h + "</th>").join("") + "</tr>";
  const body = rows.slice(1, limit ? limit + 1 : undefined)
    .map(r => "<tr>" + r.map(v => "<td>" + v + "</td>").join("") + "</tr>").join("");
  return head + body;
}

// ---- overview ----
const tiles = [
  ["Plants listed", OVERVIEW.plants.toLocaleString(), "in the register, every status"],
  ["Standing or being built", OVERVIEW.standing_mw.toLocaleString() + " MW", "GEM, WRI / ODC, IRENA solar"],
  ["Demand 2030", Math.round(OVERVIEW.demand_2030 / 1000).toLocaleString() + " TWh", "PDP medium with EE"],
  ["Demand 2040", Math.round(OVERVIEW.demand_2040 / 1000).toLocaleString() + " TWh", "peak " + OVERVIEW.peak_2040.toLocaleString() + " MW"],
  ["Hydro plants analysed", DATA.hydro_facts_count, "GloFAS catchment and 2013 flow"]];
document.getElementById("tiles").innerHTML = tiles.map(t => "<div class='tile'>" + t[0] + "<b>" + t[1] + "</b><span>" + t[2] + "</span></div>").join("");
document.getElementById("mapbox").innerHTML = MAPS.map(m => "<div><h3>" + m.title + "</h3><img src='" + m.src + "'></div>").join("");

// ---- generators ----
const bs = DATA.by_status;
Plotly.newPlot("status_chart", bs.statuses.map((s, j) => ({type: "bar", name: s, x: bs.carriers, y: bs.values.map(r => r[j])})),
  Object.assign({}, LAYOUT, {barmode: "stack", title: TITLE("Every plant listed, MW by technology and status"), yaxis: {title: "Capacity (MW)"}}), CONFIG);
const traces = [];
["baseline", "pdp_scenario4"].forEach((sc, k) => {
  const s = DATA.service[sc];
  const carriers = [...new Set(s.carrier)];
  carriers.forEach(c => traces.push({type: "bar", name: c, legendgroup: c, showlegend: k === 0,
    x: s.year.map((y, i) => s.carrier[i] === c ? [sc === "baseline" ? "baseline" : "PDP", String(y)] : null).filter(v => v).map(v => v[0] + " " + v[1]),
    y: s.mw.filter((m, i) => s.carrier[i] === c), marker: {color: DATA.colours[c]}}));
});
Plotly.newPlot("service_chart", traces, Object.assign({}, LAYOUT, {barmode: "stack",
  title: TITLE("Fixed plants in service by plan year (before what the model builds)"), yaxis: {title: "Capacity (MW)"}}), CONFIG);

const register = parseCsv(FILES.find(f => f.name === "cambodia_generators").csv);
const gHead = register[0], gRows = register.slice(1).filter(r => r.length > 1);
const ci = gHead.indexOf("carrier"), si = gHead.indexOf("status"), mi = gHead.indexOf("mw");
function fillSelect(id, values) { document.getElementById(id).innerHTML = ["(all)"].concat(values).map(v => "<option>" + v + "</option>").join(""); }
fillSelect("g_carrier", [...new Set(gRows.map(r => r[ci]))].sort());
fillSelect("g_status", [...new Set(gRows.map(r => r[si]))].sort());
function drawRegister() {
  const c = document.getElementById("g_carrier").value, s = document.getElementById("g_status").value,
        f = document.getElementById("g_find").value.toLowerCase();
  const rows = gRows.filter(r => (c === "(all)" || r[ci] === c) && (s === "(all)" || r[si] === s) && (!f || r.join(" ").toLowerCase().includes(f)));
  const mw = rows.reduce((a, r) => a + (parseFloat(r[mi]) || 0), 0);
  document.getElementById("g_count").textContent = rows.length + " plants, " + Math.round(mw).toLocaleString() + " MW";
  document.getElementById("g_table").innerHTML = htmlTable([gHead].concat(rows));
}
["g_carrier", "g_status", "g_find"].forEach(id => document.getElementById(id).oninput = drawRegister);
drawRegister();

// ---- demand ----
const L = DATA.levels;
Plotly.newPlot("levels_chart", [
  {type: "bar", name: "PDP (used)", x: L.years.map(String), y: L.pdp_energy, marker: {color: "#4F81BD"}},
  {type: "bar", name: "PyPSA-Earth's own level (not used)", x: L.years.map(String), y: L.stock_energy, marker: {color: "#F79646"}}],
  Object.assign({}, LAYOUT, {barmode: "group", title: TITLE("Annual demand: the PDP against PyPSA-Earth"), yaxis: {title: "Energy (TWh)"}}), CONFIG);
const days = Array.from({length: 365}, (_, i) => i + 1);
Plotly.newPlot("demand_chart", ["2030", "2035", "2040"].map((y, k) => ({x: days, y: DATA.demand[y].mean, mode: "lines",
  name: y + " daily mean", line: {width: 1.5, color: ["#95B3D7", "#4F81BD", "#3B618E"][k]}})),
  Object.assign({}, LAYOUT, {title: TITLE("The model's demand, daily mean of each plan year"), xaxis: {title: "Day of the year"},
                             yaxis: {title: "Demand (MW)"}}), CONFIG);
Plotly.newPlot("day_chart", Object.keys(DATA.average_day).map(m => ({x: Array.from({length: 24}, (_, h) => h),
  y: DATA.average_day[m], mode: "lines", name: MONTHS[m - 1], line: {width: 1.5}})),
  Object.assign({}, LAYOUT, {title: TITLE("Average day of each month, 2030 (local time)"), xaxis: {title: "Hour"}, yaxis: {title: "Demand (MW)"}}), CONFIG);

// ---- solar and wind ----
const R = DATA.renewable;
const reColour = n => n.startsWith("solar") ? (n.endsWith("west") ? "#EDA100" : "#A16207") : (n.endsWith("west") ? "#2A78D6" : "#0B3F7A");
Plotly.newPlot("re_month", Object.keys(R.monthly).map(n => ({x: MONTHS, y: R.monthly[n], mode: "lines+markers",
  name: n + " (" + R.annual_cf[n].toFixed(2) + ")", line: {color: reColour(n)}})),
  Object.assign({}, LAYOUT, {title: TITLE("Monthly capacity factor, 2013 (annual in brackets)"), yaxis: {title: "Capacity factor"}}), CONFIG);
Plotly.newPlot("re_day", Object.keys(R.day).map(n => ({x: Array.from({length: 24}, (_, h) => h), y: R.day[n], mode: "lines",
  name: n, line: {color: reColour(n)}})),
  Object.assign({}, LAYOUT, {title: TITLE("Average day, 2013 (local time)"), xaxis: {title: "Hour"}, yaxis: {title: "Output per MW"}}), CONFIG);
document.getElementById("cand_table").innerHTML = "<table>" + htmlTable(parseCsv(FILES.find(f => f.group === "baseline / inputs" && f.name === "candidates").csv)) + "</table>";

// ---- hydro ----
const H = DATA.hydro.plants;
Plotly.newPlot("hydro_cf", [{type: "bar", x: H.plant, y: H.annual_gwh, marker: {color: "#1BAF7A"},
  text: H.cf.map(v => "CF " + v), hovertemplate: "%{x}<br>%{y:,.0f} GWh, %{text}<extra></extra>"}],
  Object.assign({}, LAYOUT, {title: TITLE("Energy of each hydro plant in the model, 2013 flow"), yaxis: {title: "Energy (GWh a year)"},
                             xaxis: {tickangle: -45, automargin: true}, showlegend: false}), CONFIG);
Plotly.newPlot("hydro_months", [{type: "bar", x: MONTHS, y: DATA.hydro.fleet_months_2040, marker: {color: "#1BAF7A"}}],
  Object.assign({}, LAYOUT, {title: TITLE("Hydro fleet of 2040, energy by month (2013 flow)"), yaxis: {title: "Energy (GWh)"}, showlegend: false}), CONFIG);

// ---- assumptions and costs ----
document.getElementById("issue_table").innerHTML = "<table><tr><th>Area</th><th>Issue</th></tr>" +
  OVERVIEW.issues.map(r => "<tr><td>" + r.area + "</td><td>" + r.issue + "</td></tr>").join("") + "</table>";
document.getElementById("tech_costs").innerHTML = "<h3>Solar, wind, batteries</h3><div class='scroll'><table>" +
  htmlTable(parseCsv(FILES.find(f => f.group === "baseline / inputs" && f.name === "technology_costs").csv)) + "</table></div>";
document.getElementById("supply").innerHTML = "<h3>Imports</h3><div class='scroll'><table>" +
  htmlTable(parseCsv(FILES.find(f => f.group === "baseline / inputs" && f.name === "supply_points").csv)) + "</table></div>";

// ---- all tables ----
const pick = document.getElementById("t_pick");
pick.innerHTML = FILES.map((f, i) => "<option value='" + i + "'>" + f.group + " / " + f.name + "</option>").join("");
function drawTable() {
  const f = FILES[pick.value], find = document.getElementById("t_find").value.toLowerCase();
  const rows = parseCsv(f.csv).filter(r => r.length > 1);
  const body = rows.slice(1).filter(r => !find || r.join(" ").toLowerCase().includes(find));
  document.getElementById("t_count").textContent = body.length.toLocaleString() + " rows" + (body.length > 1000 ? " (first 1,000 shown)" : "");
  document.getElementById("t_table").innerHTML = htmlTable([rows[0]].concat(body), 1000);
}
pick.oninput = drawTable; document.getElementById("t_find").oninput = drawTable;
document.getElementById("t_save").onclick = () => {
  const f = FILES[pick.value];
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([f.csv], {type: "text/csv"}));
  link.download = f.name + ".csv"; link.click();
};
drawTable();
</script></body></html>
"""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    page = (PAGE.replace("__PLOTLY__", get_plotlyjs())
                .replace("__BUILT__", pd.Timestamp.now().strftime("%d %B %Y"))
                .replace("__DATA__", json.dumps(page_data(), default=float))
                .replace("__FILES__", json.dumps(table_files()))
                .replace("__MAPS__", json.dumps(map_images()))
                .replace("__OVERVIEW__", json.dumps(overview_rows(), default=float)))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(page, encoding="utf-8")
    print(f"written {OUTPUT} ({OUTPUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
