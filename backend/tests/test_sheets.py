"""Reading spreadsheets as hatcheries save them: encodings, delimiters, Excel workbooks, headers, numbers and dates."""
from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, time

import pytest

from app.services import sheets
from app.services.sheets import MissingYear, SheetError
from tests.xlsx import STYLE_NUMBER, Inline, Raw, Time, workbook

# ---------------------------------------------------------------- text files


def test_encodings():
    assert sheets.decode("Temp °C".encode("cp1252")) == ("Temp °C", "Windows-1252")
    assert sheets.decode(b"\xef\xbb\xbfTemp \xc2\xb0C") == ("Temp °C", "UTF-8")
    assert sheets.decode("Temp °C".encode()) == ("Temp °C", "UTF-8")
    assert sheets.decode("Date\tTemp °C".encode("utf-16")) == ("Date\tTemp °C", "UTF-16")


@pytest.mark.parametrize(("text", "delimiter"), [
    ("Date,Tank,pH\n11/20/26,T-01,7.9\n", ","),
    ("Date;Tank;pH;Temp\n20.11.2026;T-01;7,9;25,1\n20.11.2026;T-02;7,8;25,3\n", ";"),
    ("Date\tTank\tpH\n11/20/26\tT-01\t7.9\n", "\t"),
    ("Hatchery log;;;\n;;;\nDate;Tank;pH;Temp\n1/2/26;T-01;7,9;25,1\n", ";"),
])
def test_delimiter_is_sniffed(text, delimiter):
    assert sheets.sniff_delimiter(text) == delimiter


def test_files_that_arent_spreadsheets_say_what_to_do():
    with pytest.raises(SheetError, match=r"old Excel file \(.xls\).*\.xlsx or CSV"):
        sheets.read_table(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100, "log.xls")
    with pytest.raises(SheetError, match="old Excel file"):
        sheets.read_table(b"anything", "Season 2026.XLS")
    with pytest.raises(SheetError, match="password-protected"):
        sheets.read_table(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100, "log.xlsx")
    with pytest.raises(SheetError, match="isn't an Excel .xlsx file"):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("content.xml", "<office/>")  # an OpenDocument sheet, say
        sheets.read_table(buffer.getvalue(), "log.ods")
    with pytest.raises(SheetError, match="doesn't look like a CSV"):
        sheets.read_table(b"\x89PNG\r\n\x1a\n\x00\x00\x00", "photo.csv")
    with pytest.raises(SheetError, match="Only an Excel workbook has sheets"):
        sheets.read_table(b"Date,pH\n", "log.csv", sheet="Sheet1")


# ---------------------------------------------------------------- Excel


def test_xlsx_cells_read_as_a_person_sees_them():
    data = workbook({"Log": [
        ["Date", "Time", "Tank", "Temp", "pH", "Checked", "Note"],
        [date(2026, 11, 20), Time(7, 45), "T-01", 25.300000000000001, 7.9, True, Inline("inline text")],
        [datetime(2026, 11, 21, 14, 30), None, "T-02", 12000000, Raw("1.2E7"), False, None],
        [Raw(60, 1), None, None, Raw("29.5", STYLE_NUMBER), Raw("#DIV/0!"), None, None],
    ]})
    table = sheets.read_table(data, "log.xlsx")
    assert table.kind == "xlsx" and table.sheet == "Log" and table.sheets == ["Log"]
    assert table.rows == [
        (1, ["Date", "Time", "Tank", "Temp", "pH", "Checked", "Note"]),
        (2, ["2026-11-20", "07:45", "T-01", "25.3", "7.9", "TRUE", "inline text"]),
        (3, ["2026-11-21 14:30", "", "T-02", "12000000", "12000000", "FALSE"]),
        # Excel's 29 Feb 1900 never was; a number format with letters in quotes isn't a date
        (4, ["1900-02-29", "", "", "29.5", "#DIV/0!"]),
    ]


def test_xlsx_sparse_rows_keep_their_numbers_and_merged_cells_fill_their_range():
    data = workbook({"Log": [["Water log 2026"], [], [], ["Date", "T1", None, "T2", None],
                             [None, "Temp", "pH", "Temp", "pH"]]},
                    merges={"Log": ["A3:E3", "B6:C6", "D6:E6"]}, start_rows={"Log": 3})
    rows = sheets.read_table(data).rows
    assert rows == [
        (3, ["Water log 2026"] * 5),
        (6, ["Date", "T1", "T1", "T2", "T2"]),
        (7, ["", "Temp", "pH", "Temp", "pH"]),
    ]


def test_xlsx_takes_the_first_sheet_with_anything_in_it_or_the_one_chosen():
    data = workbook({"Cover": [], "Secret": [["Date", "pH"]], "Log": [["Date", "pH"], ["2026-11-20", 7.9]]},
                    hidden=("Secret",))
    table = sheets.read_table(data, "season.xlsx")
    assert table.sheet == "Log"  # a hidden sheet comes after the visible ones
    assert table.sheets == ["Cover", "Secret", "Log"]
    assert sheets.read_table(data, sheet="Secret").rows == [(1, ["Date", "pH"])]
    with pytest.raises(SheetError, match="no sheet called 'Logs'. The sheets are: Cover, Secret, Log."):
        sheets.read_table(data, sheet="Logs")


def test_xlsx_that_could_unpack_into_too_much_is_refused(monkeypatch):
    monkeypatch.setattr(sheets.config, "SHEET_XLSX_MAX_UNPACKED_BYTES", 500)
    with pytest.raises(SheetError, match="too large"):
        sheets.read_table(workbook({"Log": [["Date", "pH"]] + [["2026-11-20", 7.9]] * 50}))


@pytest.mark.parametrize(("serial", "expected"), [
    (1, datetime(1900, 1, 1)), (59, datetime(1900, 2, 28)), (60, None), (61, datetime(1900, 3, 1)),
    (46000, datetime(2025, 12, 9)), (46000.75, datetime(2025, 12, 9, 18, 0)),
])
def test_excel_serials(serial, expected):
    assert sheets.excel_datetime(serial) == expected


def test_excel_1904_serials():
    assert sheets.excel_datetime(0, date1904=True) == datetime(1904, 1, 1)


@pytest.mark.parametrize(("code", "kind"), [
    ("dd/mm/yyyy", "date"), ("mmm d, yyyy", "date"), ("h:mm AM/PM", "time"), ("yyyy-mm-dd hh:mm", "datetime"),
    ("0.00", None), ('0.0 "days"', None), ("[Red]0.00", None), ("General", None), ("#,##0", None),
])
def test_number_formats(code, kind):
    assert sheets.format_kind(code) == kind


# ---------------------------------------------------------------- headers


def _records(text: str) -> list[tuple[int, list[str]]]:
    return sheets.content_rows(sheets.read_table(text.encode()))


def _date_header(cells: list[str]) -> bool:
    return "Date" in cells and len([c for c in cells if c]) >= 2


def test_the_header_can_sit_under_titles_and_over_a_units_row():
    records = _records("Hatchery water log\nSeason 2026\n\nDate,Temp,Sal,pH\n,°C,ppt,\n11/20/26,25.1,29.5,7.9\n")
    header = sheets.find_header(records, _date_header)
    assert header.cells == ["Date", "Temp (°C)", "Sal (ppt)", "pH"]
    assert header.rows == [4] and header.units_row == 5 and header.before == [1, 2]
    assert records[header.body_start][0] == 6
    assert sheets.header_notes(header) == [
        "Rows 1 to 2, above the header, were read as a title or notes and not imported.",
        "Row 5 gives units, so it was read as part of the header.",
    ]
    assert sheets.find_header(_records("Notes\n1,2,3\n"), _date_header) is None


def test_a_two_row_header_is_joined_whichever_row_holds_the_date():
    def group(text: str) -> bool:
        return text.startswith("T") and text[1:].isdigit()

    names_first = _records("Date,T1,,T2,\n,Temp,pH,Temp,pH\n11/20/26,25,7.9,25.2,7.8\n")
    assert sheets.find_header(names_first, _date_header, is_group=group).cells == [
        "Date", "T1 Temp", "T1 pH", "T2 Temp", "T2 pH"]
    names_above = _records("Larval room\n,T1,,T2,\nDate,Temp,pH,Temp,pH\n11/20/26,25,7.9,25.2,7.8\n")
    header = sheets.find_header(names_above, _date_header, is_group=group)
    assert header.cells == ["Date", "T1 Temp", "T1 pH", "T2 Temp", "T2 pH"] and header.rows == [2, 3]
    # A title above an ordinary header isn't joined to it
    titled = _records("T1 water log,\nDate,Temp\n11/20/26,25\n")
    assert sheets.find_header(titled, _date_header, is_group=group).cells == ["Date", "Temp"]
    # Nor is a first data row with no numbers in it
    blanks = _records("Date,T1,Note\n11/20/26,n/a,probe out\n")
    assert sheets.find_header(blanks, _date_header, is_group=group).cells == ["Date", "T1", "Note"]


def test_season_year():
    assert sheets.season_year(["Larval runs", "2026 season", "", "runs.xlsx"]) == 2026
    assert sheets.season_year(["2025-26 season"]) is None  # two years: can't tell which a date belongs to
    assert sheets.season_year(["Log started 2026-11-20"]) == 2026
    assert sheets.season_year(["Tank 12", "pH 7.9"]) is None


# ---------------------------------------------------------------- numbers


@pytest.mark.parametrize(("text", "value", "flag"), [
    ("25.3", 25.3, None), ("25.3 C", 25.3, None), ("25.3°", 25.3, None), ("25,3 °C", 25.3, None),
    ("29.5 ppt", 29.5, None), ("~25", 25.0, "about"), ("8.1*", 8.1, "marked"), ("<0.1", 0.1, "below"),
    (">35", 35.0, "above"), ("≤ 0.05", 0.05, "below"), ("-1.5", -1.5, None), ("1.2e7", 12_000_000.0, None),
    ("1,234.5", 1234.5, None), ("1.234,5", 1234.5, None), ("2,210", 2.21, None),
    *((empty, None, None) for empty in ("", "n/a", "NA", "-", "—", "?", "x", "see note", "ND")),
])
def test_cell_clutter(text, value, flag):
    number = sheets.read_number(text)
    assert (number.value, number.flag) == (value, flag)


@pytest.mark.parametrize("text", ["7.9.1", "T1", "25 knots", "abc", "8.1 pH"])
def test_not_numbers(text):
    with pytest.raises(ValueError):
        sheets.read_number(text)


def test_a_flagged_number_says_what_was_saved():
    assert sheets.read_number("<0.1").note("<0.1") == "'<0.1' was saved as 0.1, the limit it gave; the real value was lower."
    assert sheets.read_number("25.3 C").note("25.3 C") is None


def test_decimal_commas_by_delimiter_or_by_column():
    assert sheets.read_number("2,210", decimal_comma=False).value == 2210.0  # a thousands comma
    assert sheets.read_number("25,3", decimal_comma=False).value == 25.3  # can't be thousands
    assert sheets.column_decimal_comma(["1,200"], ";") and sheets.column_decimal_comma(["1,200"], "\t")
    assert sheets.column_decimal_comma(["7,95", "8,1", "1,200"], ",")
    assert not sheets.column_decimal_comma(["2,210", "2.05"], ",")
    assert not sheets.column_decimal_comma(["2210", "2195"], None)


def test_units_typed_in_a_temperature_cell():
    assert sheets.unit_says_fahrenheit(sheets.read_number("77 F").unit) is True
    assert sheets.unit_says_fahrenheit(sheets.read_number("25 °C").unit) is False
    assert sheets.unit_says_fahrenheit(sheets.read_number("25°").unit) is None


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize(("text", "order", "expected"), [
    ("03/04/2026", "mdy", date(2026, 3, 4)), ("03/04/2026", "dmy", date(2026, 4, 3)), ("13.11.2026", "dmy", date(2026, 11, 13)),
    ("26/12/11", "ymd", date(2026, 12, 11)), ("2026-12-11", "dmy", date(2026, 12, 11)), ("20261211", "mdy", date(2026, 12, 11)),
    ("11-Dec-2026", "mdy", date(2026, 12, 11)), ("11-Dec-26", "dmy", date(2026, 12, 11)), ("Dec 11, 2026", "mdy", date(2026, 12, 11)),
    ("Thu 11 December 2026", "mdy", date(2026, 12, 11)), ("12/11/26", "mdy", date(2026, 12, 11)),
    ("46000", "mdy", date(2025, 12, 9)), ("13/11/2026", "mdy", None), ("Dec 32", "mdy", None), ("soon", "mdy", None),
])
def test_read_date(text, order, expected):
    assert sheets.read_date(text, order, 2030) == expected


def test_a_date_without_a_year_takes_the_season_or_says_so():
    assert sheets.read_date("Dec 11", year=2026) == date(2026, 12, 11)
    assert sheets.read_date("11 Dec", year=2026) == date(2026, 12, 11)
    assert sheets.read_date("11/12", "dmy", 2026) == date(2026, 12, 11)
    assert sheets.read_datetime("Nov 3 8:15", year=2026) == (date(2026, 11, 3), time(8, 15))
    for text in ("Dec 11", "11/12"):
        with pytest.raises(MissingYear):
            sheets.read_date(text)
    with pytest.raises(MissingYear):
        sheets.read_datetime("Nov 3 8:15")


def test_times_and_datetimes():
    assert sheets.read_time("0.5") == time(12, 0)
    assert sheets.read_time("8:40 pm") == time(20, 40)
    assert sheets.read_datetime("13/11/2026 08:05", "dmy") == (date(2026, 11, 13), time(8, 5))
    assert sheets.read_datetime("46000.25") == (date(2025, 12, 9), time(6, 0))
    assert sheets.read_datetime("2026-11-20 14:30") == (date(2026, 11, 20), time(14, 30))


def test_date_order_is_read_from_the_file():
    detected = sheets.detect_order(["03/11/2026", "13/11/2026", "2026-11-14"])
    assert (detected.order, detected.how) == ("dmy", "detected") and "13/11/2026" in detected.note
    assert sheets.detect_order(["11/13/2026", "11/14/2026"]).order == "mdy"
    ambiguous = sheets.detect_order(["03/04/2026", "05/06/2026"])
    assert (ambiguous.order, ambiguous.how) == ("mdy", "assumed") and "Choose day first" in ambiguous.note
    assert sheets.detect_order(["03.04.2026"]).order == "dmy"  # dots: day first, said in the note
    both = sheets.detect_order(["13/11/2026", "14/11/2026", "11/15/2026"])
    assert both.order == "dmy" and "don't fit are skipped" in both.note
    assert sheets.detect_order(["2026-11-20", "Dec 11"]).how == "not_needed"
    chosen = sheets.detect_order(["13/11/2026"], "mdy")
    assert (chosen.order, chosen.how) == ("mdy", "chosen")
    with pytest.raises(SheetError, match="mdy, dmy or ymd"):
        sheets.detect_order([], "dym")


def test_missing_value_codes_are_no_reading():
    for text in ("-999", "-9999", "-9999.0", "-99999", "-999.00"):
        number = sheets.read_number(text)
        assert (number.value, number.flag) == (None, "missing"), text
    # Only the codes themselves: a real negative number, or a 9999 that isn't a code, is still a number
    assert sheets.read_number("-99").value == -99.0
    assert sheets.read_number("9999").value == 9999.0
    assert sheets.read_number("-9998").value == -9998.0


def test_times_written_with_decimal_minutes():
    assert sheets.read_time("0005.0") == time(0, 5)
    assert sheets.read_time("1415.5") == time(14, 15, 30)
    assert sheets.read_time("2460.0") is None


def test_an_erddap_units_row_is_read_as_part_of_the_header():
    assert sheets.units_row(["UTC", "degrees_north", "1", "1e-3", "", "degree_Celsius", "microatm"])
    assert not sheets.units_row(["1", "1e-3", "1"])  # numbers alone could be a row of data
    assert not sheets.units_row(["2018-07-01T00:20:00Z", "12.1", "1"])
