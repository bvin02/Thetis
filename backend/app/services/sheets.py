"""Reading a spreadsheet the way a hatchery saves it, for the water log and run sheet imports.

A file arrives as a CSV in whatever shape Excel or a phone wrote it, or as an Excel workbook. This turns it into rows of
text cells, finds the header among title and note rows, and reads numbers and dates out of cells typed by hand. It knows
nothing about what a column means: each importer decides that, and says what it did in its preview.
"""
from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from xml.etree import ElementTree

from app import config

ORDERS = ("mdy", "dmy", "ymd")
ORDER_TEXT = {"mdy": "month first", "dmy": "day first", "ymd": "year first"}
DELIMITER_TEXT = {",": "commas", ";": "semicolons", "\t": "tabs"}

# Cells that mean "no reading": left empty, never an error
EMPTY = {
    "", "-", "--", "---", "—", "–", "n/a", "na", "n.a.", "nd", "none", "null", ".", "?", "??", "x", "xx", "nan", "#n/a",
    "tbd", "see note", "see notes", "see comment", "see comments", "not taken", "no reading", "missed", "skipped",
}
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class SheetError(ValueError):
    """Something about the file the user can fix. Each importer passes the message on as it is."""


# ---------------------------------------------------------------- a file as rows of text


@dataclass
class Table:
    rows: list[tuple[int, list[str]]]  # each row's number as the spreadsheet shows it, and its cells as text
    kind: str  # csv | xlsx
    sheet: str | None = None
    sheets: list[str] = field(default_factory=list)
    delimiter: str | None = None
    encoding: str | None = None

    def view(self, header: Header) -> dict:
        """What the preview says about how the file was read."""
        return {
            "kind": self.kind, "sheet": self.sheet, "sheets": self.sheets,
            "delimiter": DELIMITER_TEXT.get(self.delimiter or "") if self.kind == "csv" else None,
            "encoding": self.encoding, "header_rows": header.rows, "units_row": header.units_row,
        }


def read_table(data: bytes, filename: str | None = None, sheet: str | None = None) -> Table:
    """A CSV or .xlsx file as rows of text, by what the bytes are rather than what the file is called."""
    name = (filename or "").lower()
    if data.startswith(_OLE_MAGIC):
        if name.endswith((".xlsx", ".xlsm")):
            raise SheetError("That workbook is password-protected. Save a copy without the password, then import that.")
        raise SheetError("That's an old Excel file (.xls). In Excel, choose Save As and save it as .xlsx or CSV, "
                         "then import that.")
    if data.startswith(b"PK\x03\x04"):
        return read_xlsx(data, sheet)
    if name.endswith(".xls"):
        raise SheetError("That's an old Excel file (.xls). In Excel, choose Save As and save it as .xlsx or CSV, "
                         "then import that.")
    if sheet:
        raise SheetError("Only an Excel workbook has sheets to choose from.")
    text, encoding = decode(data)
    if "\x00" in text[:4096]:
        raise SheetError("That doesn't look like a CSV or an Excel .xlsx file. Save it as one of those, then import it.")
    delimiter = sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return Table([(n, cells) for n, cells in enumerate(reader, start=1)], "csv", delimiter=delimiter, encoding=encoding)


def decode(data: bytes) -> tuple[str, str]:
    """The text, and the encoding it was read in. Excel on Windows saves "°C" in Windows-1252, not UTF-8."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "UTF-16"  # Excel's "Unicode text"
    try:
        return data.decode("utf-8-sig"), "UTF-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp1252"), "Windows-1252"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "Latin-1"


def sniff_delimiter(text: str) -> str:
    """The delimiter that splits the most rows into the same number of cells. A semicolon file with decimal commas
    splits on commas too, but its header has none, so semicolons win."""
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    lines = lines[: config.SHEET_SNIFF_LINES]
    best, best_score = ",", (0, 0)
    for delimiter in (",", ";", "\t"):
        widths = [len(cells) for cells in csv.reader(lines, delimiter=delimiter) if len(cells) > 1]
        if not widths:
            continue
        width, rows = Counter(widths).most_common(1)[0]
        if (rows, width) > best_score:
            best, best_score = delimiter, (rows, width)
    return best


# ---------------------------------------------------------------- Excel


_BUILTIN_FORMATS = {
    **dict.fromkeys((14, 15, 16, 17, *range(27, 32), 34, 35, 36, *range(50, 59)), "date"),
    **dict.fromkeys((18, 19, 20, 21, 32, 33, 45, 46, 47), "time"),
    22: "datetime",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(node: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    return [child for child in node if _local(child.tag) == name]


def _text(node: ElementTree.Element) -> str:
    """The text of a shared or inline string: every run's <t>, leaving out phonetic guides."""
    parts: list[str] = []
    for child in node:
        local = _local(child.tag)
        if local == "t":
            parts.append(child.text or "")
        elif local == "r":
            parts.extend(t.text or "" for t in child if _local(t.tag) == "t")
    return "".join(parts)


def format_kind(code: str) -> str | None:
    """Whether a number format shows a date, a time, both, or neither."""
    section = code.split(";", 1)[0]
    section = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.', "", section).lower()
    has_date = "d" in section or "y" in section
    has_time = "h" in section or "s" in section
    if has_date and has_time:
        return "datetime"
    return "date" if has_date else "time" if has_time else None


def excel_datetime(serial: float, date1904: bool = False) -> datetime | None:
    """A date serial as Excel counts it. Excel's 1900 system counts 29 Feb 1900, which never was, so it has no date."""
    if date1904:
        base = datetime(1904, 1, 1)
    elif 60 <= serial < 61:
        return None
    else:
        base = datetime(1899, 12, 31) if serial < 60 else datetime(1899, 12, 30)
    try:
        return base + timedelta(seconds=round(serial * 86400))
    except OverflowError:
        return None


def _clock(at: datetime | time) -> str:
    return f"{at:%H:%M:%S}" if at.second else f"{at:%H:%M}"


def _date_text(serial: float, kind: str, date1904: bool) -> str:
    if kind == "time" and 0 <= serial < 1:
        return _clock((datetime(2000, 1, 1) + timedelta(seconds=round(serial * 86400))).time())
    at = excel_datetime(serial, date1904)
    if at is None:
        return "1900-02-29"  # as Excel shows it; it reads as no date
    if kind == "date" or (kind == "datetime" and at.time() == time(0)):
        return at.date().isoformat()
    return f"{at.date().isoformat()} {_clock(at)}"


def number_text(raw: str) -> str:
    """A stored number as a person would type it: 25.3 rather than 25.300000000000001, 12000000 rather than 1.2E7."""
    try:
        value = float(raw)
    except ValueError:
        return raw
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def _column_number(ref: str) -> int:
    number = 0
    for char in ref:
        if not char.isalpha():
            break
        number = number * 26 + ord(char.upper()) - 64
    return number


def _cell_ref(ref: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"([A-Za-z]{1,3})(\d+)", ref)
    return (int(match[2]), _column_number(match[1])) if match else None


class _Workbook:
    def __init__(self, data: bytes) -> None:
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise SheetError("That file looks damaged. Open it in Excel and save it again as .xlsx or CSV.") from None
        self.names = set(self.zip.namelist())
        if "xl/workbook.xml" not in self.names:
            raise SheetError("That isn't an Excel .xlsx file. Save it as .xlsx or CSV, then import it.")
        self.unpacked = 0

    def read(self, name: str) -> bytes | None:
        if name not in self.names:
            return None
        info = self.zip.getinfo(name)
        self.unpacked += info.file_size
        # A small file can unpack into a huge one; a log never needs this much
        if info.file_size > config.SHEET_XLSX_MAX_UNPACKED_BYTES or self.unpacked > config.SHEET_XLSX_MAX_UNPACKED_BYTES:
            raise SheetError("That workbook is too large to read. Save the sheet you need as CSV and import that.")
        content = self.zip.read(name)
        if b"<!DOCTYPE" in content[:4096] or b"<!ENTITY" in content:
            raise SheetError("That workbook has content this can't read. Save it as CSV and import that.")
        return content

    def xml(self, name: str) -> ElementTree.Element | None:
        content = self.read(name)
        if content is None:
            return None
        try:
            return ElementTree.fromstring(content)
        except ElementTree.ParseError:
            raise SheetError("That workbook looks damaged. Open it in Excel and save it again.") from None


def read_xlsx(data: bytes, sheet: str | None = None) -> Table:
    book = _Workbook(data)
    workbook = book.xml("xl/workbook.xml")
    date1904 = any(
        (pr.get("date1904") or "").lower() in ("1", "true") for pr in workbook.iter() if _local(pr.tag) == "workbookPr"
    )
    targets: dict[str, str] = {}
    rels = book.xml("xl/_rels/workbook.xml.rels")
    for rel in (rels if rels is not None else []):
        if (rel.get("Type") or "").endswith("/worksheet"):
            target = rel.get("Target") or ""
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            targets[rel.get("Id") or ""] = path
    sheets: list[tuple[str, str, bool]] = []  # name, part, hidden
    for node in workbook.iter():
        if _local(node.tag) != "sheet":
            continue
        rel_id = next((v for k, v in node.attrib.items() if _local(k) == "id"), None)
        if rel_id in targets:  # a chart sheet has no worksheet part and no cells
            sheets.append((node.get("name") or "", targets[rel_id], node.get("state") in ("hidden", "veryHidden")))
    if not sheets:
        raise SheetError("That workbook has no sheets.")
    names = [name for name, _, _ in sheets]
    if sheet is not None and sheet not in names:
        raise SheetError(f"There's no sheet called {sheet!r}. The sheets are: {', '.join(names)}.")

    shared = _shared_strings(book)
    styles = _date_styles(book)
    chosen = [s for s in sheets if s[0] == sheet] if sheet is not None else (
        [s for s in sheets if not s[2]] + [s for s in sheets if s[2]])
    first_rows: list[tuple[int, list[str]]] | None = None
    first_name = None
    for name, part, _ in chosen:
        rows = _sheet_rows(book, part, shared, styles, date1904)
        if first_rows is None:
            first_rows, first_name = rows, name
        if any(any(c.strip() for c in cells) for _, cells in rows):
            return Table(rows, "xlsx", sheet=name, sheets=names)
    return Table(first_rows or [], "xlsx", sheet=first_name, sheets=names)


def _shared_strings(book: _Workbook) -> list[str]:
    root = book.xml("xl/sharedStrings.xml")
    return [] if root is None else [_text(si) for si in _children(root, "si")]


def _date_styles(book: _Workbook) -> list[str | None]:
    """For each cell style, whether its number format shows a date or time."""
    root = book.xml("xl/styles.xml")
    if root is None:
        return []
    custom: dict[int, str | None] = {}
    for node in root.iter():
        if _local(node.tag) == "numFmt":
            try:
                custom[int(node.get("numFmtId") or "")] = format_kind(node.get("formatCode") or "")
            except ValueError:
                continue
    kinds: list[str | None] = []
    for cell_xfs in (n for n in root if _local(n.tag) == "cellXfs"):
        for xf in _children(cell_xfs, "xf"):
            try:
                number_format = int(xf.get("numFmtId") or 0)
            except ValueError:
                number_format = 0
            kinds.append(custom[number_format] if number_format in custom else _BUILTIN_FORMATS.get(number_format))
    return kinds


def _sheet_rows(book: _Workbook, part: str, shared: list[str], styles: list[str | None],
                date1904: bool) -> list[tuple[int, list[str]]]:
    content = book.read(part)
    if content is None:
        return []
    grid: dict[int, dict[int, str]] = {}
    merges: list[str] = []
    row_number, column = 0, 0
    try:
        for event, node in ElementTree.iterparse(io.BytesIO(content), events=("start", "end")):
            local = _local(node.tag)
            if event == "start":
                if local == "row":
                    row_number = int(node.get("r") or row_number + 1)
                    column = 0
                continue
            if local == "c":
                at = _cell_ref(node.get("r") or "")
                row, column = at if at else (row_number, column + 1)
                text = _cell_text(node, shared, styles, date1904)
                if text and column <= config.SHEET_MAX_COLUMNS:
                    grid.setdefault(row, {})[column] = text
                node.clear()
            elif local == "row":
                node.clear()
            elif local == "mergeCell":
                merges.append(node.get("ref") or "")
    except (ElementTree.ParseError, ValueError):
        raise SheetError("That workbook looks damaged. Open it in Excel and save it again.") from None

    # A merged cell holds its value in its top-left cell only; a person reads it across the whole range
    for ref in merges:
        corners = [_cell_ref(end) for end in ref.split(":")]
        if len(corners) != 2 or None in corners:
            continue
        (top, left), (bottom, right) = corners
        value = grid.get(top, {}).get(left)
        if not value:
            continue
        last_row = max(grid, default=top)
        for r in range(top, min(bottom, last_row) + 1):
            for c in range(left, min(right, config.SHEET_MAX_COLUMNS) + 1):
                grid.setdefault(r, {}).setdefault(c, value)
    return [(r, [grid[r].get(c, "") for c in range(1, max(grid[r]) + 1)]) for r in sorted(grid)]


def _cell_text(node: ElementTree.Element, shared: list[str], styles: list[str | None], date1904: bool) -> str:
    kind = node.get("t") or "n"
    value = next((child.text or "" for child in node if _local(child.tag) == "v"), None)
    if kind == "inlineStr":
        inline = next((child for child in node if _local(child.tag) == "is"), None)
        return "" if inline is None else _text(inline)
    if value is None:
        return ""
    if kind == "s":
        try:
            return shared[int(value)]
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "TRUE" if value.strip() == "1" else "FALSE"
    if kind in ("str", "e", "d"):
        return value  # a formula's text, an error such as #DIV/0!, or an ISO date
    try:
        style = styles[int(node.get("s") or 0)]
    except (ValueError, IndexError):
        style = None
    if style:
        try:
            return _date_text(float(value), style, date1904)
        except ValueError:
            return value
    return number_text(value)


# ---------------------------------------------------------------- finding the header


@dataclass
class Header:
    position: int  # in the records, of the header's last row; the body starts after it (and after a units row)
    cells: list[str]
    rows: list[int]  # the sheet rows the header came from
    units_row: int | None = None
    before: list[int] = field(default_factory=list)  # sheet rows above the header, read as titles or notes
    body_start: int = 0


_UNIT_WORDS = {
    "c", "°c", "ºc", "degc", "deg c", "f", "°f", "ºf", "degf", "deg f", "°", "ppt", "‰", "psu", "g/kg", "nbs", "mg/l",
    "mgl", "ppm", "%", "% sat", "%sat", "µmol/kg", "μmol/kg", "umol/kg", "µm", "um", "ntu", "mv", "cells/ml", "",
}


# The units an ERDDAP or other data-archive CSV writes in its second row (UDUNITS names)
_ARCHIVE_UNIT_WORDS = {
    "utc", "gmt", "degrees_north", "degrees_east", "degree_north", "degree_east", "degree_celsius", "degree_c",
    "degrees_celsius", "celsius", "m", "dbar", "microatm", "uatm", "µatm", "μatm", "umol kg-1", "µmol kg-1",
    "micromol kg-1", "umol/l", "mg l-1", "mg/l", "ml/l", "percent", "pss-78",
}
_DIMENSIONLESS = {"1", "1e-3", "0.001"}  # UDUNITS for a ratio such as pH or Ω, and for practical salinity


def unit_cell(text: str) -> bool:
    return _unit(text).lower() in _UNIT_WORDS | _ARCHIVE_UNIT_WORDS


def units_row(cells: list[str]) -> bool:
    """A row of units under the header: every cell a unit or blank, and at least one a unit word. "1" and "1e-3" count
    only beside a unit word, so a data row of 1s is never taken for one."""
    filled = [c for c in cells if c.strip()]
    if not filled or not all(unit_cell(c) or _unit(c).lower() in _DIMENSIONLESS for c in filled):
        return False
    return any(unit_cell(c) for c in filled)


def _numeric(text: str) -> bool:
    try:
        return read_number(text).value is not None
    except ValueError:
        return False


def find_header(records: list[tuple[int, list[str]]], is_header: Callable[[list[str]], bool], *,
                is_group: Callable[[str], bool] | None = None) -> Header | None:
    """The first row near the top that `is_header` accepts, so title rows, blank rows and notes above it are passed over.

    A two-row header, such as tank names over the parameters measured in each, is joined into one: "T1" over "Temp"
    reads "T1 Temp", and a merged tank name covers every column under it. A row of units under the header ("°C", "ppt")
    goes into each column's name, where the importers read units from.
    """
    position = next((i for i, (_, cells) in enumerate(records[: config.SHEET_HEADER_SEARCH_ROWS]) if is_header(cells)),
                    None)
    if position is None:
        return None
    first = last = position
    cells = list(records[position][1])
    if is_group is not None:
        below = records[position + 1][1] if position + 1 < len(records) else []
        above = records[position - 1][1] if position > 0 else []
        if _group_row(cells, is_group, alone=False) and _label_row(below):
            cells, last = _join(cells, below, is_group), position + 1
        elif _group_row(above, is_group, alone=True):
            cells, first = _join(above, cells, is_group), position - 1
    header = Header(last, cells, [records[i][0] for i in range(first, last + 1)],
                    before=[n for n, _ in records[:first]], body_start=last + 1)
    if last + 1 < len(records):
        units = records[last + 1][1]
        if units_row(units):
            header.units_row, header.body_start = records[last + 1][0], last + 2
            units = units + [""] * (len(cells) - len(units))
            header.cells = [f"{h} ({_unit(u)})" if h.strip() and _unit(u) and _unit(u).lower() not in _DIMENSIONLESS
                            else h for h, u in zip(cells, units, strict=False)]
    return header


def _unit(text: str) -> str:
    return text.strip().strip("()[]").strip()


def _dated(text: str) -> bool:
    try:
        return read_datetime(text) is not None
    except MissingYear:
        return True


def _label_row(cells: list[str]) -> bool:
    """A row of names, such as the parameters under a row of tank names: no numbers, dates or blanks written as "n/a"."""
    filled = [c for c in cells if c.strip()]
    if any(c.strip().lower() in EMPTY or _numeric(c) or _dated(c) for c in filled):
        return False
    return len(filled) >= 2


def _group_row(cells: list[str], is_group: Callable[[str], bool], *, alone: bool) -> bool:
    """A row naming tanks or lines. Read alone, every name in it must be one, so a title row isn't taken for it."""
    filled = [c.strip() for c in cells if c.strip()]
    groups = [c for c in filled if is_group(c)]
    return bool(groups) and (not alone or len(groups) == len(filled))


def _join(upper: list[str], lower: list[str], is_group: Callable[[str], bool]) -> list[str]:
    joined: list[str] = []
    group = None
    for index in range(max(len(upper), len(lower))):
        top = upper[index].strip() if index < len(upper) else ""
        bottom = lower[index].strip() if index < len(lower) else ""
        if top:
            group = top if is_group(top) else None
        if group and bottom:
            joined.append(f"{group} {bottom}")
        else:
            joined.append(bottom or top)
    return joined


def blank(cells: list[str]) -> bool:
    return all(not c.strip() for c in cells)


def comment(cells: list[str]) -> bool:
    return bool(cells) and cells[0].lstrip().startswith("#")


def content_rows(table: Table) -> list[tuple[int, list[str]]]:
    return [(n, cells) for n, cells in table.rows if not blank(cells) and not comment(cells)]


def season_year(texts: Iterable[str]) -> int | None:
    """The one year that titles, notes, a sheet name or a file name mention, such as "2026 season"."""
    years: set[int] = set()
    for text in texts:
        for year, span in re.findall(r"(?<!\d)(19[5-9]\d|20\d\d)(?:\s*[-/–]\s*(\d\d)(?![\d/.-]))?", text or ""):
            years.add(int(year))
            if span:  # "2025-26 season": two years, so neither can be taken for a date
                years.add(int(year) + 1)
    return years.pop() if len(years) == 1 else None


def header_notes(header: Header) -> list[str]:
    notes = []
    if header.before:
        verb = "was" if len(header.before) == 1 else "were"
        notes.append(f"{rows_text(header.before)}, above the header, {verb} read as a title or notes and not imported.")
    if len(header.rows) > 1:
        notes.append(f"The header is on {rows_text(header.rows).lower()}, read together.")
    if header.units_row:
        notes.append(f"Row {header.units_row} gives units, so it was read as part of the header.")
    return notes


def rows_text(rows: list[int]) -> str:
    if len(rows) == 1:
        return f"Row {rows[0]}"
    if rows == list(range(rows[0], rows[-1] + 1)):
        return f"Rows {rows[0]} to {rows[-1]}"
    return "Rows " + ", ".join(str(r) for r in rows)


# ---------------------------------------------------------------- numbers


@dataclass
class Number:
    value: float | None
    flag: str | None = None  # below | above | about | marked: the cell said more than its number; missing: a -9999
    unit: str | None = None  # a unit typed after the number, such as "C" or "ppt"

    def note(self, text: str) -> str | None:
        """What the preview says about a cell whose number isn't all it said."""
        if self.value is None or self.flag is None:
            return None
        shown = number_text(repr(self.value))
        return {
            "below": f"{text.strip()!r} was saved as {shown}, the limit it gave; the real value was lower.",
            "above": f"{text.strip()!r} was saved as {shown}, the limit it gave; the real value was higher.",
            "about": f"{text.strip()!r} was saved as {shown}; the sheet marked it as approximate.",
            "marked": f"{text.strip()!r} was saved as {shown}; the * may point to a note on the sheet.",
        }[self.flag]


_UNIT_SUFFIX = re.compile(
    r"(?i)(°\s*[cf]?|º\s*[cf]?|deg\s*[cf]?|[cf]|ppt|‰|psu|g/kg|mg/l|mgl|ppm|%|µmol/kg|μmol/kg|umol/kg)"
)
_FLAGS = (("<=", "below"), ("≤", "below"), ("<", "below"), (">=", "above"), ("≥", "above"), (">", "above"),
          ("~", "about"), ("≈", "about"), ("ca.", "about"), ("approx.", "about"), ("approx", "about"))


def to_float(text: str, decimal_comma: bool = True) -> float:
    """"25.3", "25,3", "1,234.5", "1.234,5" or "1,200". A single comma before exactly three digits could be either,
    so `decimal_comma` decides: true when the file's cells aren't split by commas, or the column uses them throughout."""
    raw = text.strip().replace(" ", "").replace(" ", "").replace("'", "")
    if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", raw) and (raw.count(",") > 1 or "." in raw or not decimal_comma):
        raw = raw.replace(",", "")
    elif re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})+,\d+", raw) or re.fullmatch(r"[-+]?\d{1,3}(\.\d{3}){2,}", raw):
        raw = raw.replace(".", "").replace(",", ".")
    elif raw.count(",") == 1 and "." not in raw:
        raw = raw.replace(",", ".")
    value = float(raw)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(text)
    return value


def strip_marks(raw: str) -> tuple[str, str | None]:
    """"<0.1" -> ("0.1", "below"), "8.1*" -> ("8.1", "marked")."""
    flag = None
    for mark, meaning in _FLAGS:
        if raw.lower().startswith(mark):
            flag, raw = meaning, raw[len(mark):].strip()
            break
    if raw.endswith("*"):
        flag, raw = flag or "marked", raw.rstrip("*").strip()
    return raw, flag


def read_number(text: str, *, decimal_comma: bool = True) -> Number:
    """A number from a cell typed by hand: "25.3 C", "~25", "8.1*", "<0.1" or "n/a". ValueError when it isn't one."""
    raw = text.strip()
    if raw.lower() in EMPTY:
        return Number(None)
    raw, flag = strip_marks(raw)
    match = re.fullmatch(r"([-+]?[\d.,'  ]*\d(?:[eE][-+]?\d+)?)\s*(.*)", raw)
    if not match:
        raise ValueError(text)
    number, unit = match[1], match[2].strip()
    if unit and not _UNIT_SUFFIX.fullmatch(unit):
        raise ValueError(text)
    value = to_float(number, decimal_comma)
    if value in config.SHEET_MISSING_CODES and flag is None and not unit:
        return Number(None, "missing")
    return Number(value, flag, unit or None)


def unit_says_fahrenheit(unit: str | None) -> bool | None:
    """True for "F" or "°F", False for "C" or "°C", None for any other unit or none."""
    if not unit:
        return None
    letter = unit.lower().replace("°", "").replace("º", "").replace("deg", "").strip()
    return {"f": True, "c": False}.get(letter)


def column_decimal_comma(cells: list[str], delimiter: str | None) -> bool:
    """Whether "1,200" in this column is 1.2. In a semicolon or tab file it is; in a comma file or a workbook only when
    the column writes its decimals with commas throughout and never with a dot."""
    if delimiter in (";", "\t"):
        return True
    commas = dots = 0
    for cell in cells:
        number = re.sub(r"^[<>~≈≤≥]=?|\*+$", "", cell.strip()).strip()
        if re.fullmatch(r"[-+]?\d+,\d+", number):
            commas += 1
        elif re.fullmatch(r"[-+]?\d*\.\d+", number):
            dots += 1
    return commas > 0 and dots == 0


# ---------------------------------------------------------------- dates and times


class MissingYear(ValueError):
    """A date with no year, in a file that doesn't say which season it is."""


_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10,
    "nov": 11, "dec": 12, "january": 1, "february": 2, "march": 3, "april": 4, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
_SKIP_WORDS = {"st", "nd", "rd", "th", "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun",
               "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "of"}


def _year(text: str) -> int:
    value = int(text)
    if len(text) == 2:
        return value + (2000 if value < 70 else 1900)
    return value


def _serial(text: str) -> datetime | None:
    """A date column holding Excel's day count, as it shows when the cell lost its date format."""
    if not re.fullmatch(r"\d{5}(?:\.\d+)?", text):
        return None
    value = float(text)
    return excel_datetime(value) if config.SHEET_SERIAL_MIN <= value <= config.SHEET_SERIAL_MAX else None


def read_date(text: str, order: str = "mdy", year: int | None = None) -> date | None:
    """A date in any common way of writing one. `order` says how to read 03/04/2026; `year` fills in a date written
    without one ("Dec 11", "11/12"). Raises MissingYear for such a date when there's no year to use."""
    raw = text.strip()
    try:
        if match := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", raw):
            return date(int(match[1]), int(match[2]), int(match[3]))
        if match := re.fullmatch(r"(20\d\d|19\d\d)(\d\d)(\d\d)", raw):
            return date(int(match[1]), int(match[2]), int(match[3]))
        if (serial := _serial(raw)) is not None:
            return serial.date()
        if match := re.fullmatch(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})", raw):
            a, b, c = int(match[1]), int(match[3]), match[4]
            if order == "ymd" and len(c) == 2:
                return date(_year(match[1].zfill(2)), b, int(c))
            month, day = (b, a) if order == "dmy" else (a, b)
            return date(_year(c), month, day)
        if match := re.fullmatch(r"(\d{1,2})([/.])(\d{1,2})\.?", raw):
            a, b = int(match[1]), int(match[3])
            month, day = (b, a) if order == "dmy" else (a, b)
            date(2000, month, day)  # 2000 is a leap year, so 29 Feb is a real date here
            if year is None:
                raise MissingYear(text)
            return date(year, month, day)
    except ValueError as error:
        if isinstance(error, MissingYear):
            raise
        return None
    return _named_month(raw, year)


def _named_month(raw: str, year: int | None) -> date | None:
    """"11-Dec-2026", "Dec 11", "December 11, 2026", "Thu 11 Dec 26"."""
    if not re.fullmatch(r"[A-Za-z0-9 ,./'-]+", raw):
        return None
    tokens = re.findall(r"[a-z]+|\d+", raw.lower())
    months = [t for t in tokens if t in _MONTHS]
    numbers = [t for t in tokens if t.isdigit()]
    if len(months) != 1 or any(t.isalpha() and t not in _MONTHS and t not in _SKIP_WORDS for t in tokens):
        return None
    month = _MONTHS[months[0]]
    if len(numbers) == 1 and len(numbers[0]) <= 2:
        day_text, year_text = numbers[0], None
    elif len(numbers) == 2 and len(numbers[0]) <= 2:
        day_text, year_text = numbers
    elif len(numbers) == 2 and len(numbers[0]) == 4:  # "2026 Dec 11"
        year_text, day_text = numbers
    else:
        return None
    if year_text is not None and len(year_text) not in (2, 4):
        return None
    try:
        date(2000, month, int(day_text))
    except ValueError:
        return None
    if year_text is None:
        if year is None:
            raise MissingYear(raw)
        chosen = year
    else:
        chosen = _year(year_text)
    try:
        return date(chosen, month, int(day_text))
    except ValueError:
        return None


def read_time(text: str) -> time | None:
    """8:40, 08:40:15, 8:40 AM, 8:40pm, 8 a.m., 0840 or 840, or a fraction of a day as Excel stores a time."""
    raw = re.sub(r"\s+", " ", text.strip().lower().replace(".", ""))
    if not raw:
        return None
    if match := re.fullmatch(r"(\d{1,2})(\d{2})\.(\d+)", text.strip()):
        # "1415.5": hours, minutes and decimal minutes, as data archives write a time
        h, m = int(match[1]), int(match[2])
        s = min(round(float(f"0.{match[3]}") * 60), 59)
        return time(h, m, s) if h <= 23 and m <= 59 else None
    if re.fullmatch(r"0?\.\d+", text.strip()):
        seconds = round(float(text) * 86400)
        return (datetime(2000, 1, 1) + timedelta(seconds=seconds)).time() if seconds < 86400 else None
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?::(\d{2}))? ?(am|pm|a|p)?", raw)
    if match:
        hour, minute, second, half = match.groups()
        if minute is None and half is None:
            return None  # "8" alone could be anything
    else:
        match = re.fullmatch(r"(\d{1,2})(\d{2})", raw)
        if not match:
            return None
        (hour, minute), second, half = match.groups(), None, None
    h, m, s = int(hour), int(minute or 0), int(second or 0)
    if half:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if half.startswith("p") else 0)
    if h > 23 or m > 59 or s > 59:
        return None
    return time(h, m, s)


def read_datetime(text: str, order: str = "mdy", year: int | None = None) -> tuple[date, time | None] | None:
    """A date with or without a time, as one cell holds it. Raises MissingYear as `read_date` does."""
    raw = text.strip()
    if not raw:
        return None
    if re.match(r"\d{4}-\d\d-\d\d", raw):
        try:
            when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            pass
        else:
            if when.tzinfo is not None:
                when = when.astimezone().replace(tzinfo=None)  # the app keeps naive local times
            has_time = bool(re.search(r"\d[T ]\d", raw))
            return when.date(), when.time() if has_time else None
    if (serial := _serial(raw)) is not None:
        return serial.date(), serial.time() if "." in raw else None
    day = read_date(raw, order, year)
    if day is not None:
        return day, None
    lacked_year = False
    for split in re.finditer(r"[T ]+", raw):
        head, tail = raw[: split.start()], raw[split.end():]
        clock = read_time(tail)
        if clock is None:
            continue
        try:
            day = read_date(head.rstrip(","), order, year)
        except MissingYear:
            lacked_year = True
            continue
        if day is not None:
            return day, clock
    if lacked_year:
        raise MissingYear(text)
    return None


@dataclass
class DateOrder:
    order: str  # mdy | dmy | ymd
    how: str  # chosen | detected | assumed | not_needed
    note: str | None = None

    def view(self) -> dict:
        return {"date_order": self.order, "date_order_how": self.how, "date_order_note": self.note}


def detect_order(cells: Iterable[str], chosen: str | None = None) -> DateOrder:
    """How to read dates like 03/04/2026 in this file. One date that only works day first (13/03/2026) settles it for
    the whole file; when every date works both ways, month first is kept and the preview says so."""
    if chosen:
        if chosen not in ORDERS:
            raise SheetError("The date order must be mdy, dmy or ymd.")
        return DateOrder(chosen, "chosen", f"Dates read {ORDER_TEXT[chosen]}, as chosen.")
    day_first = month_first = either = dots = 0
    day_example = month_example = either_example = ""
    for cell in cells:
        match = re.match(r"\s*(\d{1,2})([/.-])(\d{1,2})(?:\2(\d{2}|\d{4}))?(?!\d)", cell)
        if not match or (match[2] == "-" and match[4] is None):
            continue
        a, b = int(match[1]), int(match[3])
        dots += match[2] == "."
        if a > 12 and 1 <= b <= 12:
            day_first += 1
            day_example = day_example or cell.strip()
        elif b > 12 and 1 <= a <= 12:
            month_first += 1
            month_example = month_example or cell.strip()
        elif 1 <= a <= 12 and 1 <= b <= 12:
            either += 1
            either_example = either_example or cell.strip()
    if day_first and month_first:
        order = "dmy" if day_first > month_first else "mdy"
        return DateOrder(order, "detected", f"Some dates only work day first ({day_example}) and some only month first "
                                            f"({month_example}). They were read {ORDER_TEXT[order]}, and dates that "
                                            "don't fit are skipped.")
    if day_first:
        return DateOrder("dmy", "detected", f"Dates read day first, because {day_example} only works that way.")
    if month_first:
        return DateOrder("mdy", "detected", f"Dates read month first, because {month_example} only works that way.")
    if either:
        if dots * 2 > either:
            return DateOrder("dmy", "assumed", f"Every date works either way, such as {either_example}. Dates written "
                                               "with dots are usually day first, so they were read day first. "
                                               "Choose month first if that's wrong.")
        return DateOrder("mdy", "assumed", f"Every date works either way, such as {either_example}. They were read "
                                           "month first. Choose day first if that's wrong.")
    return DateOrder("mdy", "not_needed")


def full_date_year(cells: Iterable[str]) -> int | None:
    """The one year that a column's dates with a year share, for its dates without one."""
    years = set()
    for cell in cells:
        try:
            when = read_datetime(cell, "mdy", None)
        except MissingYear:
            continue
        if when is not None:
            years.add(when[0].year)
    return years.pop() if len(years) == 1 else None
