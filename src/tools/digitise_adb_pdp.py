"""Digitise the ADB summary of Cambodia's Power Development Master Plan 2022-2040.

    python src/tools/digitise_adb_pdp.py

Source
    Asian Development Bank (2024). Technical Assistance Consultant's Report, Project 52096-001:
    "Cambodia: Support for a Sustainable Power Sector. Cambodia Power Development Master Plan 2022-2040".
    Prepared by Intelligent Energy Systems (IES). February 2024. PUBLIC.
    A copy is kept at fixed_data/adb_pdp_2022_2040/52096-001-tacr-en_0.pdf.

What is digitised, and how
    Tables 1, 2, 3 (demand)              typed from the page images (pages 5 to 7 of the report)
    Tables 4 and 5 (generation lists)    read from the PDF's text with `pdftotext -table` (xpdf 4),
                                         one row per line; the two rows whose name runs over two lines
                                         are joined
    Figure 4 and the Executive Summary   the installed capacity the report states for 2030 and 2040,
                                         and the bar labels of 2022 and 2025 in Figure 4
    Figure 5 and Figure 7 tables         the investment requirements, typed from the page images

    Table 6 (the list of transmission assets) is not digitised: the model has one Cambodian node.

Checks
    The script stops if the generation lists do not add up to the installed capacity the report
    states for 2030 and 2040 (Executive Summary, page 2-3), once the fleet standing before 2022 is
    added. That fleet is not listed in the report; it is worked out as the stated 2030 capacity less
    the Table 4 additions of 2022-2030, and agrees with the 2022 bar labels of Figure 4.

Output: fixed_data/adb_pdp_2022_2040/
    table1_energy_demand_summary.csv, table2_energy_demand_gwh.csv, table3_peak_demand_mw.csv,
    table4_generation_plan_scenario4.csv, table5_generation_plan_scenario5.csv,
    installed_capacity_stated.csv, fleet_before_2022.csv, investment_generation_musd.csv,
    investment_transmission_musd.csv, adb_pdp_digitised.xlsx (all of them, one sheet each)
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "fixed_data" / "adb_pdp_2022_2040"
PDF_NAME = "52096-001-tacr-en_0.pdf"
PDF_ORIGINAL = ROOT.parent / "asean-energy-model" / "data" / "data-kh" / "docs" / PDF_NAME
SOURCE = "ADB TA 52096-001 (Feb 2024), Cambodia Power Development Master Plan 2022-2040"


# =================================================================================================
# Tables 1 to 3: demand (typed from the page images)
# =================================================================================================
YEARS = list(range(2022, 2041))

# Table 2 Energy Demand Forecast (GWh) - All Cases (page 6)
#                  Low with EE, Low no EE, Med with EE, Med no EE, High with EE, High no EE
TABLE2 = [
    (14274, 14899, 16217, 17233, 18664, 20128),
    (15851, 16788, 18181, 19704, 21558, 23546),
    (17428, 18678, 20144, 21915, 24453, 27163),
    (19004, 20200, 22108, 24184, 27347, 30985),
    (20090, 21761, 23702, 26513, 29624, 34391),
    (21176, 23368, 25296, 28911, 31902, 37898),
    (22261, 25011, 26891, 31364, 34179, 41489),
    (23347, 26696, 28485, 33882, 36456, 45174),
    (24432, 28424, 30080, 36465, 38734, 48956),
    (26033, 30196, 32380, 39114, 41966, 52836),
    (27634, 32012, 34679, 41831, 45197, 56816),
    (29235, 33874, 36979, 44618, 48429, 60898),
    (30837, 35782, 39279, 47475, 51661, 65086),
    (32438, 37737, 41579, 50405, 54892, 69379),
    (34247, 39741, 44183, 53408, 58555, 73782),
    (36056, 41794, 46786, 56486, 62218, 78296),
    (37865, 43898, 49390, 59641, 65881, 82923),
    (39674, 46052, 51994, 62874, 69544, 87666),
    (41483, 48260, 54597, 66187, 73207, 92527),
]

# Table 3 Peak Demand Forecast (MW) - All Cases (page 7), same columns
TABLE3 = [
    (2471, 2473, 2723, 2822, 3016, 3251),
    (2680, 2738, 3056, 3213, 3497, 3840),
    (2892, 3046, 3336, 3574, 3981, 4430),
    (3104, 3294, 3612, 3944, 4466, 5053),
    (3281, 3549, 3883, 4324, 4838, 5609),
    (3458, 3811, 4149, 4715, 5210, 6180),
    (3628, 4079, 4409, 5115, 5571, 6766),
    (3805, 4354, 4663, 5525, 5942, 7367),
    (3982, 4635, 4910, 5947, 6313, 7984),
    (4243, 4924, 5285, 6379, 6840, 8616),
    (4504, 5220, 5659, 6822, 7366, 9265),
    (4770, 5524, 6034, 7276, 7901, 9931),
    (5031, 5835, 6408, 7742, 8428, 10614),
    (5292, 6154, 6783, 8220, 8955, 11314),
    (5587, 6481, 7207, 8710, 9553, 12032),
    (5882, 6816, 7631, 9212, 10151, 12768),
    (6190, 7159, 8055, 9726, 10770, 13523),
    (6485, 7510, 8479, 10253, 11368, 14296),
    (6781, 7870, 8903, 10794, 11967, 15089),
]
CASES = ["low_with_ee", "low_no_ee", "medium_with_ee", "medium_no_ee", "high_with_ee", "high_no_ee"]

# Table 1 Energy Demand Forecast (GWh) and average annual growth rates (page 5)
TABLE1 = [
    {"case": "Base (without EE)", "gwh_2015": 6144, "gwh_2019": 11705, "gwh_2020": 12290, "gwh_2025": 24184,
     "gwh_2030": 36465, "gwh_2035": 50405, "gwh_2040": 66187, "growth_2019_2015_pct": 17.5,
     "growth_2023_2019_pct": 13.9, "growth_2025_2019_pct": 12.9, "growth_2030_2019_pct": 11.5,
     "growth_2040_2019_pct": 8.8},
    {"case": "Base (with EE)", "gwh_2015": 6144, "gwh_2019": 11705, "gwh_2020": 12290, "gwh_2025": 22108,
     "gwh_2030": 30080, "gwh_2035": 41579, "gwh_2040": 54597, "growth_2019_2015_pct": 17.5,
     "growth_2023_2019_pct": 9.4, "growth_2025_2019_pct": 9.5, "growth_2030_2019_pct": 9.4,
     "growth_2040_2019_pct": 7.7},
]


def demand_table(rows: list[tuple], unit: str) -> pd.DataFrame:
    """Table 2 or Table 3 as one row per year and one column per case."""
    table = pd.DataFrame(rows, columns=[f"{case}_{unit}" for case in CASES])
    table.insert(0, "year", YEARS)
    return table


# =================================================================================================
# Tables 4 and 5: the generation lists (read from the PDF text)
# =================================================================================================
TECHNOLOGIES = ["Solar PV", "Laos Imports", "Thailand Imports", "Coal", "Hydro", "BESS", "Biomass", "Wind",
                "CCGT/ICE"]

# year, project name, technology (CCGT/ICE may carry a footnote number), MW, province
ROW = re.compile(
    r"^\s*(?P<year>20[234]\d)\s{2,}(?P<name>.+?)\s{2,}"
    r"(?P<technology>Solar\s+PV|Laos Imports|Thailand Imports|Coal|Hydro|BESS|Biomass|Wind|CCGT/ICE\d*)"
    r"\s+(?P<mw>\d[\d,]*)\s+(?P<province>.+?)\s*$"
)
# the first line of a name that runs over two lines: "Battery Energy Storage Plant (BESS) -"
NAME_START = re.compile(r"^\s*(Battery Energy Storage\s+Plant\s+\(BESS\)\s*-)\s*$")


def pdf_text(pdf: Path) -> str:
    """Pages 10 to 15 of the report (Tables 4 and 5) as laid-out text."""
    with tempfile.TemporaryDirectory() as folder:
        text_file = Path(folder) / "pages.txt"
        subprocess.run(["pdftotext", "-table", "-f", "10", "-l", "15", str(pdf), str(text_file)], check=True)
        return text_file.read_text(encoding="utf-8", errors="replace")


def tidy_name(name: str) -> str:
    """One space between words, and the report's long dash as a plain hyphen."""
    name = name.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", name).strip()


def generation_lists(text: str) -> dict[str, pd.DataFrame]:
    """Table 4 and Table 5, one row per project, in the order of the report."""
    tables = {"scenario4": [], "scenario5": []}
    current = "scenario4"
    pending_name = ""
    for line in text.splitlines():
        if "Contingency" in line and "Scenario 5" in line:
            current = "scenario5"
            continue
        if "Annex 3" in line:
            break

        start = NAME_START.match(line)
        if start:
            pending_name = start.group(1)
            continue

        match = ROW.match(line)
        if not match:
            continue
        name = match.group("name")
        if pending_name:
            # the second line of a split name holds only its number: "10" of "(BESS) - 10"
            name = f"{pending_name} {name}"
            pending_name = ""
        technology = re.sub(r"\s+", " ", match.group("technology"))
        technology = "CCGT/ICE" if technology.startswith("CCGT/ICE") else technology
        tables[current].append({
            "year_online": int(match.group("year")),
            "project": tidy_name(name),
            "technology": technology,
            "capacity_mw": float(match.group("mw").replace(",", "")),
            "province": tidy_name(match.group("province")),
        })
    return {key: pd.DataFrame(rows) for key, rows in tables.items()}


# =================================================================================================
# What the report states about installed capacity (Executive Summary and Figure 4)
# =================================================================================================
# Executive Summary, page 3: "the installed capacity supply mix in 2030 ... by 2040 ...", in MW
STATED = {
    2030: {"Coal": 2266, "Hydro": 1558, "Fuel Oil": 490, "CCGT/ICE": 0, "Solar PV": 1005, "BESS": 200,
           "Biomass": 98, "Laos Imports": 3095, "Thailand Imports": 700, "Wind": 0, "EE savings": 1215},
    2040: {"Coal": 2266, "Hydro": 2973, "Fuel Oil": 490, "CCGT/ICE": 900, "Solar PV": 3155, "BESS": 620,
           "Biomass": 198, "Laos Imports": 3095, "Thailand Imports": 1000, "Wind": 0, "EE savings": 2205},
}

# Figure 4 bar labels (page 7), MW. The 2022 bar also shows small Thai and Vietnamese imports
# without labels (about 200 and 250 MW by eye); they are gone by 2026 and are not needed here.
FIGURE4_LABELS = [
    {"year": 2022, "technology": "Coal", "mw": 1216},
    {"year": 2022, "technology": "Hydro", "mw": 1328},
    {"year": 2022, "technology": "Solar PV", "mw": 415},
    {"year": 2022, "technology": "Laos Imports", "mw": 445},
    {"year": 2025, "technology": "Coal", "mw": 2266},
    {"year": 2025, "technology": "Hydro", "mw": 1328},
    {"year": 2025, "technology": "Solar PV", "mw": 705},
    {"year": 2025, "technology": "Laos Imports", "mw": 995},
    {"year": 2025, "technology": "EE savings", "mw": 395},
]


def stated_table() -> pd.DataFrame:
    rows = []
    for year, mix in STATED.items():
        for technology, mw in mix.items():
            rows.append({"year": year, "technology": technology, "capacity_mw": mw,
                         "source": "Executive Summary, page 3"})
    return pd.DataFrame(rows)


def fleet_before_2022(plan: pd.DataFrame) -> pd.DataFrame:
    """What stood before 2022: the stated 2030 capacity less what Table 4 adds in 2022-2030."""
    added = plan[plan["year_online"] <= 2030].groupby("technology")["capacity_mw"].sum()
    rows = []
    for technology, mw_2030 in STATED[2030].items():
        if technology == "EE savings":
            continue
        before = mw_2030 - float(added.get(technology, 0.0))
        rows.append({"technology": technology, "capacity_mw": before,
                     "how": f"stated 2030 ({mw_2030:,} MW) less Table 4 additions 2022-2030 "
                            f"({added.get(technology, 0.0):,.0f} MW)"})
    return pd.DataFrame(rows)


def check_against_stated(plan: pd.DataFrame, before: pd.DataFrame) -> list[str]:
    """Problems: where the fleet before 2022 plus Table 4 does not give the stated 2040 capacity, or
    where it does not give the Figure 4 labels of 2022 and 2025."""
    problems = []
    standing = before.set_index("technology")["capacity_mw"]
    for year in [2022, 2025, 2040]:
        added = plan[plan["year_online"] <= year].groupby("technology")["capacity_mw"].sum()
        total = standing.add(added, fill_value=0.0)
        expected = {label["technology"]: label["mw"] for label in FIGURE4_LABELS if label["year"] == year}
        if year == 2040:
            expected = {key: value for key, value in STATED[2040].items() if key != "EE savings"}
        for technology, mw in expected.items():
            if technology == "EE savings":
                continue
            if abs(total.get(technology, 0.0) - mw) > 0.5:
                problems.append(f"{year} {technology}: lists give {total.get(technology, 0.0):,.0f} MW, "
                                f"the report says {mw:,} MW")
    return problems


# =================================================================================================
# Investment (Figure 5 and Figure 7 tables, typed), million USD of 2019
# =================================================================================================
INVESTMENT_GENERATION = [
    {"technology": "Coal", "committed_2022_25": 2254, "planned_2026_40": 0, "total_2022_40": 2254},
    {"technology": "Hydro", "committed_2022_25": 0, "planned_2026_40": 4137, "total_2022_40": 4137},
    {"technology": "CCGT/ICE", "committed_2022_25": 0, "planned_2026_40": 676, "total_2022_40": 676},
    {"technology": "Biomass", "committed_2022_25": 50, "planned_2026_40": 335, "total_2022_40": 385},
    {"technology": "Solar PV", "committed_2022_25": 224, "planned_2026_40": 1110, "total_2022_40": 1333},
    {"technology": "Battery", "committed_2022_25": 12, "planned_2026_40": 463, "total_2022_40": 475},
    {"technology": "Total", "committed_2022_25": 2539, "planned_2026_40": 6720, "total_2022_40": 9260},
]
INVESTMENT_TRANSMISSION = [
    {"item": "Projects", "committed_2022_25": 816, "planned_2022_40": 379, "total_2022_40": 1194},
    {"item": "Transformers (3-winding)", "committed_2022_25": 0, "planned_2022_40": 74, "total_2022_40": 74},
    {"item": "Transformers (2-winding)", "committed_2022_25": 0, "planned_2022_40": 311, "total_2022_40": 311},
    {"item": "Reactive plant", "committed_2022_25": 0, "planned_2022_40": 28, "total_2022_40": 28},
    {"item": "Series capacitors", "committed_2022_25": 0, "planned_2022_40": 34, "total_2022_40": 34},
    {"item": "Resilience", "committed_2022_25": 0, "planned_2022_40": 155, "total_2022_40": 155},
    {"item": "Total", "committed_2022_25": 816, "planned_2022_40": 980, "total_2022_40": 1796},
]


def implied_unit_costs(plan: pd.DataFrame) -> pd.DataFrame:
    """USD/kW implied by Figure 5: a technology's investment over the MW Table 4 adds in the same years.

    Information only: the report gives no unit costs. 'Committed 2022-25' is set against the
    additions of 2022-2025 and 'Planned 2026-40' against those of 2026-2040.
    """
    names = {"Battery": "BESS"}
    rows = []
    for entry in INVESTMENT_GENERATION:
        technology = names.get(entry["technology"], entry["technology"])
        if technology == "Total":
            continue
        for period, first, last, musd in [("committed 2022-25", 2022, 2025, entry["committed_2022_25"]),
                                          ("planned 2026-40", 2026, 2040, entry["planned_2026_40"])]:
            in_period = plan[(plan["technology"] == technology) & plan["year_online"].between(first, last)]
            mw = float(in_period["capacity_mw"].sum())
            rows.append({
                "technology": technology, "period": period, "investment_musd": musd, "added_mw": mw,
                "implied_usd_per_kw": round(musd * 1000.0 / mw) if mw > 0 and musd > 0 else None,
            })
    return pd.DataFrame(rows)


# =================================================================================================
# Writing
# =================================================================================================
def main() -> None:
    TARGET.mkdir(parents=True, exist_ok=True)
    pdf = TARGET / PDF_NAME
    if not pdf.exists():
        shutil.copy2(PDF_ORIGINAL, pdf)

    lists = generation_lists(pdf_text(pdf))
    plan4 = lists["scenario4"]
    plan5 = lists["scenario5"]
    before = fleet_before_2022(plan4)
    problems = check_against_stated(plan4, before)
    if problems:
        raise SystemExit("The digitised lists do not match the report:\n  " + "\n  ".join(problems))

    tables = {
        "table1_energy_demand_summary": pd.DataFrame(TABLE1),
        "table2_energy_demand_gwh": demand_table(TABLE2, "gwh"),
        "table3_peak_demand_mw": demand_table(TABLE3, "mw"),
        "table4_generation_plan_scenario4": plan4,
        "table5_generation_plan_scenario5": plan5,
        "installed_capacity_stated": stated_table(),
        "figure4_bar_labels": pd.DataFrame(FIGURE4_LABELS),
        "fleet_before_2022": before,
        "investment_generation_musd": pd.DataFrame(INVESTMENT_GENERATION),
        "investment_transmission_musd": pd.DataFrame(INVESTMENT_TRANSMISSION),
        "implied_unit_costs": implied_unit_costs(plan4),
    }
    for name, table in tables.items():
        table.to_csv(TARGET / f"{name}.csv", index=False)

    with pd.ExcelWriter(TARGET / "adb_pdp_digitised.xlsx", engine="openpyxl") as writer:
        readme = pd.DataFrame({"About": [
            SOURCE + ". Digitised by src/tools/digitise_adb_pdp.py.",
            "Currency: real 2019 USD. Capacity: MW as sent out.",
            "Tables 1-3: demand, typed from the report. Tables 4-5: generation lists, read from the PDF text.",
            "fleet_before_2022: not listed in the report; the stated 2030 capacity less the Table 4 additions to 2030.",
            "implied_unit_costs: Figure 5 investment over the MW added in the same years; information only.",
            "Table 6 (transmission assets) is not digitised: the model has one Cambodian node.",
        ]})
        readme.to_excel(writer, sheet_name="README", index=False)
        for name, table in tables.items():
            table.to_excel(writer, sheet_name=name[:31], index=False)

    print(f"Table 4: {len(plan4)} projects, {plan4['capacity_mw'].sum():,.0f} MW")
    print(f"Table 5: {len(plan5)} projects, {plan5['capacity_mw'].sum():,.0f} MW")
    print("Fleet before 2022:")
    print(before.to_string(index=False))
    print("Implied unit costs:")
    print(tables["implied_unit_costs"].to_string(index=False))
    print(f"Written to {TARGET}")


if __name__ == "__main__":
    main()
