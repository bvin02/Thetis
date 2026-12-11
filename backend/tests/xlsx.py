"""Small .xlsx workbooks built in memory for tests, so no binary file is committed and each test shows what's in it.

Cells: a str is a shared string, Inline("x") an inline string, an int or float a number, a bool a boolean, a date or
datetime a number with a date format, Time(h, m) a fraction of a day with a time format, Raw(value, style) any number
with a style below, and None no cell at all.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from xml.sax.saxutils import escape

STYLE_DATE = 1  # built-in format 14, m/d/yyyy
STYLE_DATETIME = 2  # custom format dd/mm/yyyy hh:mm
STYLE_TIME = 3  # built-in format 20, h:mm
STYLE_NUMBER = 4  # custom format 0.00 "ppt": not a date, though the format has letters


@dataclass
class Inline:
    text: str


@dataclass
class Time:
    hour: int
    minute: int


@dataclass
class Raw:
    value: float | str
    style: int = 0


def serial(when: date | datetime) -> float:
    """Excel's day count in the 1900 system, for dates after February 1900."""
    if isinstance(when, datetime):
        delta = when - datetime(1899, 12, 30)
        return delta.days + delta.seconds / 86400
    return float((when - date(1899, 12, 30)).days)


def _column(index: int) -> str:
    name = ""
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def workbook(sheets: dict[str, list[list]], *, merges: dict[str, list[str]] | None = None,
             hidden: tuple[str, ...] = (), start_rows: dict[str, int] | None = None) -> bytes:
    shared: list[str] = []
    parts: dict[str, str] = {}
    for number, (name, rows) in enumerate(sheets.items(), start=1):
        lines = []
        first = (start_rows or {}).get(name, 1)
        for r, row in enumerate(rows, start=first):
            cells = []
            for c, value in enumerate(row, start=1):
                ref = f"{_column(c)}{r}"
                if value is None:
                    continue
                if isinstance(value, bool):
                    cells.append(f'<c r="{ref}" t="b"><v>{int(value)}</v></c>')
                elif isinstance(value, Inline):
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value.text)}</t></is></c>')
                elif isinstance(value, str):
                    if value not in shared:
                        shared.append(value)
                    cells.append(f'<c r="{ref}" t="s"><v>{shared.index(value)}</v></c>')
                elif isinstance(value, datetime):
                    cells.append(f'<c r="{ref}" s="{STYLE_DATETIME}"><v>{serial(value)!r}</v></c>')
                elif isinstance(value, date):
                    cells.append(f'<c r="{ref}" s="{STYLE_DATE}"><v>{serial(value):g}</v></c>')
                elif isinstance(value, Time):
                    cells.append(f'<c r="{ref}" s="{STYLE_TIME}"><v>{(value.hour * 60 + value.minute) / 1440!r}</v></c>')
                elif isinstance(value, Raw):
                    cells.append(f'<c r="{ref}" s="{value.style}"><v>{value.value}</v></c>')
                else:
                    cells.append(f'<c r="{ref}"><v>{value!r}</v></c>')
            if cells:
                lines.append(f'<row r="{r}">{"".join(cells)}</row>')
        merged = "".join(f'<mergeCell ref="{ref}"/>' for ref in (merges or {}).get(name, []))
        parts[f"xl/worksheets/sheet{number}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(lines)}</sheetData>'
            + (f'<mergeCells count="{len((merges or {})[name])}">{merged}</mergeCells>' if merged else "")
            + "</worksheet>"
        )
    states = {name: ' state="hidden"' if name in hidden else "" for name in sheets}
    sheet_list = "".join(
        f'<sheet name="{escape(name)}" sheetId="{n}" r:id="rId{n}"{states[name]}/>' for n, name in enumerate(sheets, start=1)
    )
    rels = "".join(
        f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{n}.xml"/>' for n in range(1, len(sheets) + 1)
    )
    strings = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared)
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types '
                               'xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{sheet_list}</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>'
        ),
        "xl/sharedStrings.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{strings}</sst>'
        ),
        "xl/styles.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="2"><numFmt numFmtId="164" formatCode="dd/mm/yyyy hh:mm"/>'
            '<numFmt numFmtId="165" formatCode="0.00 &quot;ppt&quot;"/></numFmts>'
            '<cellXfs count="5"><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="20"/>'
            '<xf numFmtId="165"/></cellXfs></styleSheet>'
        ),
        **parts,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()
