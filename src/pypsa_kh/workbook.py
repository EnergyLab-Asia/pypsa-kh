"""The Excel workbook: the same inputs as a scenario folder, in a form that is pleasant to edit.

    scenario folder (CSV)  --to-excel-->  workbook (.xlsx)  --to-csv-->  scenario folder (CSV)

    python -m pypsa_kh.workbook to-excel scenario_data/baseline scenario_data/pypsa_kh_inputs.xlsx
    python -m pypsa_kh.workbook to-csv   scenario_data/pypsa_kh_inputs.xlsx scenario_data/my_case

The workbook has one sheet per input table, with the table's name and columns (tables.py), and
three sheets of its own that the model does not read:

    README     how to use the workbook, and what every sheet is for (first sheet)
    columns    what every column of every sheet means
    lists      the choices behind the drop-down cells

What makes it friendly
    - the header of every column carries a comment that says what the column means and its unit
    - TRUE/FALSE, node, carrier and kind cells are drop-down lists
    - headers are frozen and filterable; required and optional columns have different colours
    - the README sheet links to every sheet

Row 1 of every sheet must stay the header row: that is how the workbook is read back.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import settings
from .inputs import Inputs, read_inputs, read_scenario, read_workbook, write_scenario
from .tables import (BY_NAME, DISPATCHABLE_CARRIERS, HYDRO_KINDS, RENEWABLE_CARRIERS, TABLES, Table,
                     column_help_table)

# ---- the look -----------------------------------------------------------------------------------
TITLE_BLUE = "1F497D"
FILL_REQUIRED = PatternFill("solid", fgColor=TITLE_BLUE)          # a column the model needs
FILL_OPTIONAL = PatternFill("solid", fgColor="7F93AD")            # a column that may be left empty or out
FILL_SERIES = PatternFill("solid", fgColor="1BAF7A")              # a series column of an hourly/monthly table
FILL_NOTE = PatternFill("solid", fgColor="F5F7FA")
FONT_HEADER = Font(name="Calibri", bold=True, color="FFFFFF")
FONT_BODY = Font(name="Calibri")
THIN = Side(style="thin", color="E3E7ED")
MOST_ROWS_WITH_VALIDATION = 2000        # drop-downs reach this far below the last filled row

# Columns that hold free text and so are wide and wrapped
LONG_TEXT = ("note", "source", "description", "issue", "what it means", "meaning")


# =================================================================================================
# Writing
# =================================================================================================
def choices_for(table: Table, column_name: str, inputs: Inputs) -> list[str] | None:
    """The drop-down list of a column, or None when it is free."""
    domestic = inputs.domestic_buses()
    neighbours = inputs.neighbour_buses()

    if column_name == "bus":
        if table.name in ("demands",):
            return domestic + neighbours
        if table.name == "supply_points":
            return neighbours
        if table.name == "provinces" or table.name in ("candidates", "hydro_plants", "dispatchable_plants",
                                                       "renewable_plants", "storage_plants"):
            return domestic
    if column_name in ("bus0", "bus1"):
        return domestic + neighbours
    if column_name == "carrier":
        if table.name == "dispatchable_plants":
            return sorted(DISPATCHABLE_CARRIERS)
        if table.name == "renewable_plants":
            return list(RENEWABLE_CARRIERS)
        if table.name == "storage_plants":
            return ["battery"]
        if table.name == "candidates":
            return [*RENEWABLE_CARRIERS, "battery"]
    if column_name == "kind" and table.name == "hydro_plants":
        return list(HYDRO_KINDS)
    if column_name == "status":
        return ["operating", "under construction", "committed", "planned", "candidate"]
    if column_name == "monthly_profile":
        return [column for column in inputs.hydro_monthly.columns if column != "month"]
    if column_name == "profile":
        return [column for column in inputs.renewable_profiles.columns if column != "hour"]
    if column_name == "curve":
        return [column for column in inputs.demand_curves.columns if column != "hour"]
    return None


def column_description(table: Table, column_name: str):
    """The Column a header belongs to (price_2030 belongs to price_<year>), or None for a series column."""
    for column in table.columns:
        if column.name == column_name:
            return column
        if "<year>" in column.name and column_name.startswith(column.name.split("<year>")[0]):
            return column
    return None


def column_width(name: str, values: pd.Series) -> float:
    """A width that shows the header and most of the values."""
    if name in LONG_TEXT:
        return 60.0
    longest_value = 0
    filled = values.dropna()
    if len(filled):
        longest_value = int(filled.astype(str).str.len().quantile(0.95))
    return float(min(42, max(len(name) + 4, longest_value + 2, 9)))


def excel_value(value):
    """A cell value openpyxl can write: NaN becomes an empty cell, numpy types become Python's."""
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return int(value)
    return value


def write_table_sheet(book: Workbook, table: Table, frame: pd.DataFrame, inputs: Inputs, lists_sheet,
                      list_ranges: dict) -> None:
    """One table as a formatted sheet."""
    sheet = book.create_sheet(table.name)
    rows = len(frame)

    # ---- the header row -----------------------------------------------------------------------------
    for column_number, name in enumerate(frame.columns, start=1):
        cell = sheet.cell(row=1, column=column_number, value=name)
        described = column_description(table, name)
        if described is None:
            cell.fill = FILL_SERIES
            comment = "One series. Its header is the name other sheets refer to."
        else:
            cell.fill = FILL_REQUIRED if described.required else FILL_OPTIONAL
            comment = described.meaning
        cell.font = FONT_HEADER
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        note = Comment(comment, "pypsa-kh")
        note.width = 320
        note.height = 110
        cell.comment = note

    # ---- the values ---------------------------------------------------------------------------------
    for row_number, values in enumerate(frame.itertuples(index=False), start=2):
        for column_number, value in enumerate(values, start=1):
            sheet.cell(row=row_number, column=column_number, value=excel_value(value))

    # ---- widths, wrapping, frozen header, filter ----------------------------------------------------
    for column_number, name in enumerate(frame.columns, start=1):
        letter = get_column_letter(column_number)
        sheet.column_dimensions[letter].width = column_width(name, frame[name])
        if name in LONG_TEXT and not table.wide:
            for row_number in range(2, rows + 2):
                sheet.cell(row=row_number, column=column_number).alignment = Alignment(wrap_text=True, vertical="top")
    sheet.row_dimensions[1].height = 32
    sheet.freeze_panes = "B2"
    if rows and not table.wide:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(frame.columns))}{rows + 1}"

    # ---- drop-down lists ----------------------------------------------------------------------------
    if table.wide:
        return
    last_row = rows + MOST_ROWS_WITH_VALIDATION
    for column_number, name in enumerate(frame.columns, start=1):
        described = column_description(table, name)
        letter = get_column_letter(column_number)
        cells = f"{letter}2:{letter}{last_row}"

        if described is not None and described.kind == "switch":
            validation = DataValidation(type="list", formula1='"TRUE,FALSE"', allow_blank=True)
            validation.error = "Choose TRUE or FALSE"
            validation.errorTitle = name
            sheet.add_data_validation(validation)
            validation.add(cells)
            continue

        choices = choices_for(table, name, inputs)
        if not choices:
            continue
        # the choices live on the `lists` sheet, so that a long list is not cut off
        key = (table.name, name)
        if key not in list_ranges:
            list_column = len(list_ranges) + 1
            lists_sheet.cell(row=1, column=list_column, value=f"{table.name}.{name}").font = Font(bold=True)
            for offset, choice in enumerate(choices, start=2):
                lists_sheet.cell(row=offset, column=list_column, value=choice)
            list_letter = get_column_letter(list_column)
            lists_sheet.column_dimensions[list_letter].width = 28
            list_ranges[key] = f"lists!${list_letter}$2:${list_letter}${len(choices) + 1}"
        validation = DataValidation(type="list", formula1=f"={list_ranges[key]}", allow_blank=True)
        validation.showErrorMessage = False             # a new name (a new profile, say) may be typed
        sheet.add_data_validation(validation)
        validation.add(cells)


def write_readme_sheet(book: Workbook, inputs: Inputs, written: list[Table]) -> None:
    """The first sheet: how to use the workbook and what every sheet is for."""
    sheet = book.create_sheet("README", 0)
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["A"].width = 3
    sheet.column_dimensions["B"].width = 24
    sheet.column_dimensions["C"].width = 110

    sheet["B2"] = "PyPSA-KH inputs"
    sheet["B2"].font = Font(name="Calibri", size=20, bold=True, color=TITLE_BLUE)
    sheet["B3"] = "Capacity expansion model of Cambodia: one node, with imports from its neighbours."
    sheet["B3"].font = Font(name="Calibri", color="5B6573")

    how_to = [
        "How to use this workbook",
        "1.  Each sheet is one input table. Edit the cells; add or delete rows as you need. Keep row 1 (the headers) as it is.",
        "2.  Hover over a header cell to read what the column means and its unit. The `columns` sheet lists them all.",
        "3.  Cells with a small arrow are drop-down lists (TRUE/FALSE, node, carrier ...).",
        "4.  Switch a row off with active = FALSE instead of deleting it: the row then stays on record.",
        "5.  Save, then run:   python run_model.py scenario_data/pypsa_kh_inputs.xlsx --name my_case",
        "     The workbook is first written to scenario_data/my_case/ as CSV files, and the model reads those.",
        "6.  To go back from a scenario folder to a workbook:   python -m pypsa_kh.workbook to-excel scenario_data/my_case my_case.xlsx",
        "",
        "Header colours:   dark blue = the model needs the column     grey-blue = may be left empty     green = a series (hourly or monthly)",
        "Units: MW, GWh, USD (constant), USD/MWh, t CO2. An empty cell means 'not given': the sheet's default then applies.",
    ]
    row = 5
    for line in how_to:
        cell = sheet.cell(row=row, column=2, value=line)
        cell.font = Font(name="Calibri", bold=(row == 5), color=TITLE_BLUE if row == 5 else "1F2A37", size=12 if row == 5 else 11)
        row += 1

    row += 1
    sheet.cell(row=row, column=2, value="Sheet").font = FONT_HEADER
    sheet.cell(row=row, column=3, value="What it holds").font = FONT_HEADER
    sheet.cell(row=row, column=2).fill = FILL_REQUIRED
    sheet.cell(row=row, column=3).fill = FILL_REQUIRED
    row += 1
    for table in written:
        link = sheet.cell(row=row, column=2, value=table.name)
        link.hyperlink = f"#'{table.name}'!A1"
        link.font = Font(name="Calibri", color="0563C1", underline="single")
        purpose = sheet.cell(row=row, column=3, value=table.purpose)
        purpose.alignment = Alignment(wrap_text=True, vertical="top")
        for column in (2, 3):
            sheet.cell(row=row, column=column).border = Border(bottom=THIN)
        row += 1
    for name, purpose in (("columns", "What every column of every sheet means (not read by the model)."),
                          ("lists", "The choices behind the drop-down cells (not read by the model).")):
        link = sheet.cell(row=row, column=2, value=name)
        link.hyperlink = f"#'{name}'!A1"
        link.font = Font(name="Calibri", color="0563C1", underline="single")
        sheet.cell(row=row, column=3, value=purpose)
        row += 1


def write_columns_sheet(book: Workbook) -> None:
    """What every column means."""
    sheet = book.create_sheet("columns")
    table = column_help_table()
    for column_number, name in enumerate(table.columns, start=1):
        cell = sheet.cell(row=1, column=column_number, value=name)
        cell.fill = FILL_REQUIRED
        cell.font = FONT_HEADER
    for row_number, values in enumerate(table.itertuples(index=False), start=2):
        for column_number, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_number, column=column_number, value=value)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for letter, width in (("A", 22), ("B", 28), ("C", 10), ("D", 10), ("E", 110)):
        sheet.column_dimensions[letter].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:E{len(table) + 1}"


def write_workbook(inputs: Inputs, path: str | Path) -> Path:
    """Write the inputs as a formatted Excel workbook."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    book.remove(book.active)
    lists_sheet = book.create_sheet("lists")
    list_ranges = {}

    # the settings sheet always shows every setting, with its description
    frames = dict(inputs.tables)
    frames["settings"] = settings.settings_table(inputs.settings)

    written = []
    for table in TABLES:
        if table.name not in frames:
            continue
        write_table_sheet(book, table, frames[table.name], inputs, lists_sheet, list_ranges)
        written.append(table)

    write_columns_sheet(book)
    book.move_sheet("lists", offset=len(book.sheetnames))          # last
    write_readme_sheet(book, inputs, written)
    book.save(path)
    return path


# =================================================================================================
# The two conversions
# =================================================================================================
def scenario_to_workbook(folder: str | Path, path: str | Path) -> Path:
    """A scenario folder of CSV files -> an Excel workbook."""
    return write_workbook(read_scenario(folder), path)


def workbook_to_scenario(path: str | Path, folder: str | Path) -> Path:
    """An Excel workbook -> a scenario folder of CSV files."""
    return write_scenario(read_workbook(path), folder)


def main(arguments: list[str] | None = None) -> None:
    """The command line: to-excel and to-csv."""
    parser = argparse.ArgumentParser(description="Convert the PyPSA-KH inputs between CSV files and Excel.")
    commands = parser.add_subparsers(dest="command", required=True)

    to_excel = commands.add_parser("to-excel", help="a scenario folder -> a workbook")
    to_excel.add_argument("scenario", help="the scenario folder, e.g. scenario_data/baseline")
    to_excel.add_argument("workbook", help="the workbook to write, e.g. scenario_data/pypsa_kh_inputs.xlsx")

    to_csv = commands.add_parser("to-csv", help="a workbook -> a scenario folder")
    to_csv.add_argument("workbook", help="the workbook to read")
    to_csv.add_argument("scenario", help="the scenario folder to write, e.g. scenario_data/my_case")

    chosen = parser.parse_args(arguments)
    if chosen.command == "to-excel":
        written = scenario_to_workbook(chosen.scenario, chosen.workbook)
    else:
        written = workbook_to_scenario(chosen.workbook, chosen.scenario)
    print(f"Wrote {written}")


if __name__ == "__main__":
    main(sys.argv[1:])
