"""The water log: readings a hatchery already keeps, imported from a CSV or added one at a time.

Hatcheries log temperature, salinity, pH, Ω and oxygen per tank or per seawater line, often several times a day. Vibrio
and corrosive water can kill larvae within a day, faster than photos show it, so these readings count in the rules as
soon as they're saved. Importing is two steps: `preview` reads the file and writes nothing, `commit` saves it.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlmodel import Session, or_, select

from app import config, models
from app.rules.text import fmt_when
from app.services.world import settings_for

VALUE_KEYS = ("temp_c", "salinity_ppt", "ph", "omega_arag", "do_mgl", "alkalinity_umol_kg")
LABELS = {
    "datetime": "Date and time", "date": "Date", "time": "Time", "tank": "Tank", "line": "Line", "place": "Tank or line",
    "temp_c": "Temperature °C", "salinity_ppt": "Salinity ppt", "ph": "pH", "omega_arag": "Ω aragonite",
    "do_mgl": "Oxygen mg/L", "alkalinity_umol_kg": "Alkalinity µmol/kg",
}
# Which hatchery setting says a value is plausible seawater, on top of the hard limits every reading must meet
PLAUSIBLE = {
    "temp_c": "dose_valid_temp_c", "salinity_ppt": "dose_valid_salinity_ppt", "ph": "dose_valid_ph",
    "omega_arag": "dose_valid_omega", "alkalinity_umol_kg": "plausible_alkalinity_umol_kg",
}
MAX_PROBLEMS = 200
HEADER_SEARCH_ROWS = 10
EXTRA_KEY_MAX_CHARS = 40

_EMPTY = {"", "-", "--", "—", "–", "n/a", "na", "nd", "none", "null", "."}
_NAME_WORDS = {"id", "no", "num", "number", "name", "code"}


class WaterLogError(ValueError):
    """Something about the file or the reading the user can fix. Becomes a 422 with this message."""


# ---------------------------------------------------------------- columns


@dataclass
class Column:
    index: int
    header: str
    field: str | None  # None: ignored
    extra_key: str | None = None
    fahrenheit: bool = False
    note: str | None = None


def _tokens(header: str) -> list[str]:
    text = header.lower().replace("ω", " omega ").replace("°", " deg ").replace("µ", "u").replace("μ", "u")
    return re.findall(r"[a-z0-9]+", text.replace("₂", "2"))


def extra_key(header: str) -> str:
    """"NH3 (mg/L)" -> "nh3_mgl", a name that reads the same in any log."""
    key = "_".join(t for t in _tokens(header.replace("%", " pct ")) if t != "deg").replace("mg_l", "mgl")
    return key[:EXTRA_KEY_MAX_CHARS] or "value"


def field_for(header: str) -> tuple[str | None, bool]:
    """What a header names, and whether it says °F. Units are read from the header only, never guessed from values.
    A value in a unit the app doesn't store goes to `extra` under its own name, so nothing is converted by a guess."""
    tokens = _tokens(header)
    words = set(tokens)
    if not tokens:
        return None, False
    if words == {"date", "time"} or tokens in (["datetime"], ["timestamp"], ["time", "stamp"], ["date", "and", "time"],
                                                ["sampled", "at"], ["measured", "at"]):
        return "datetime", False
    if tokens in (["date"], ["day"], ["sample", "date"], ["log", "date"]):
        return "date", False
    if tokens in (["time"], ["sample", "time"], ["time", "of", "day"]):
        return "time", False
    if tokens[0] == "tank" and set(tokens[1:]) <= _NAME_WORDS:
        return ("place", False) if tokens[1:] == ["line"] else ("tank", False)
    if words == {"tank", "line"} or tokens in (["place"], ["location"]):
        return "place", False
    rest = tokens[1:] if tokens[0] in ("seawater", "sw") else tokens
    if rest and rest[0] in ("line", "intake", "inlet") and set(rest[1:]) <= _NAME_WORDS:
        return "line", False
    if words & {"air", "calcite"}:
        return None, False
    if words & {"temp", "temperature", "tempc", "tempf", "celsius", "fahrenheit"} or tokens in (
            ["deg", "c"], ["deg", "f"], ["degc"], ["degf"], ["c"], ["f"]):
        return "temp_c", bool(words & {"f", "degf", "tempf", "fahrenheit"})
    if words & {"sal", "salinity", "ppt", "psu"}:
        return "salinity_ppt", False
    if tokens[0] == "ph":
        return "ph", False
    if any(t.startswith("omega") for t in tokens) or words & {"arag", "aragonite"}:
        return "omega_arag", False
    if tokens[0] in ("do", "o2", "oxygen") or words >= {"dissolved", "oxygen"} or words >= {"dissolved", "o2"}:
        if "%" in header or words & {"sat", "saturation", "pct", "percent", "umol", "um", "ml"}:
            return None, False
        return "do_mgl", False
    if words & {"alk", "alkalinity", "ta"}:
        if words & {"mg", "mgl", "caco3", "ppm", "meq", "dkh"}:
            return None, False
        return "alkalinity_umol_kg", False
    return None, False


# ---------------------------------------------------------------- cells


def parse_number(text: str) -> float | None:
    """A number, or None for an empty cell. Raises ValueError for anything else."""
    raw = text.strip()
    if raw.lower() in _EMPTY:
        return None
    if raw.count(",") == 1 and "." not in raw:
        raw = raw.replace(",", ".")  # a decimal comma, as a European spreadsheet writes it
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def parse_time(text: str) -> time | None:
    """8:40, 08:40:15, 8:40 AM, 8:40pm, 8 a.m., 0840 or 840."""
    raw = re.sub(r"\s+", " ", text.strip().lower().replace(".", ""))
    if not raw:
        return None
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


_MONTH_FORMATS = ("%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%b %d %Y", "%b %d, %Y", "%d-%B-%Y", "%B %d %Y", "%B %d, %Y")


def parse_date(text: str) -> date | None:
    """ISO (2026-12-10), US month first (12/10/2026, 12/10/26) or a month name (10-Dec-2026)."""
    raw = text.strip()
    try:
        if match := re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", raw):
            return date(int(match[1]), int(match[2]), int(match[3]))
        if match := re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})", raw):
            year = int(match[3]) + (2000 if len(match[3]) == 2 else 0)
            return date(year, int(match[1]), int(match[2]))
    except ValueError:
        return None
    for pattern in _MONTH_FORMATS:
        try:
            return datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    return None


def parse_datetime(text: str) -> tuple[date, time | None] | None:
    """A date with or without a time, as one cell holds it."""
    raw = text.strip()
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        pass
    else:
        if when.tzinfo is not None:
            when = when.astimezone().replace(tzinfo=None)  # the app keeps naive local times
        has_time = bool(re.search(r"\d[T ]\d", raw))
        return when.date(), when.time() if has_time else None
    day = parse_date(raw)
    if day is not None:
        return day, None
    for split in (re.match(r"(\S+)[T ]+(.+)", raw), re.match(r"(\D+ \d{1,2},? \d{4}) (.+)", raw)):
        if split is None:
            continue
        day, clock = parse_date(split[1]), parse_time(split[2])
        if day is not None and clock is not None:
            return day, clock
    return None


# ---------------------------------------------------------------- places


def _place_key(name: str) -> str:
    """"T-03", "t3" and "T03" read the same; so do "Line 1" and "line1"."""
    return re.sub(r"\d+", lambda m: str(int(m[0])), re.sub(r"[^a-z0-9]", "", name.lower()))


class Places:
    """Tanks and lines, found by id or by name, ignoring case, spaces and dashes."""

    def __init__(self, session: Session) -> None:
        self.tanks = self._index((t.id, [t.id]) for t in session.exec(select(models.Tank)))
        self.lines = self._index((x.id, [x.id, x.name]) for x in session.exec(select(models.Line)))
        self.line_names = {x.id: x.name for x in session.exec(select(models.Line))}

    @staticmethod
    def _index(items) -> dict[str, str | None]:
        found: dict[str, str | None] = {}
        for place_id, names in items:
            for name in names:
                key = _place_key(name)
                # Two places with the same key: the name can't say which, so neither matches it
                found[key] = place_id if found.get(key, place_id) == place_id else None
        return found

    def tank(self, name: str) -> str | None:
        name = re.sub(r"(?i)^tank\s*", "", name.strip()) or name
        return self.tanks.get(_place_key(name))

    def line(self, name: str) -> str | None:
        key = _place_key(name)
        if key.isdigit():
            key = f"l{key}"  # a line column often says just "2" for line L2
        return self.lines.get(key)


# ---------------------------------------------------------------- reading a file


@dataclass
class Problem:
    row: int
    column: str | None
    message: str
    kind: str  # skipped: the row wasn't saved | left_out: only this cell was | note: saved, worth knowing


@dataclass
class Row:
    row: int
    tank_id: str | None
    line_id: str | None
    measured_at: datetime
    values: dict[str, float]
    extra: dict[str, float]
    duplicate: bool = False

    def signature(self) -> tuple:
        return _signature(self.tank_id, self.line_id, self.measured_at, self.values, self.extra)


@dataclass
class Parsed:
    columns: list[Column]
    rows: list[Row] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    rows_read: int = 0

    @property
    def new_rows(self) -> list[Row]:
        return [r for r in self.rows if not r.duplicate]

    @property
    def skipped_rows(self) -> int:
        return len({p.row for p in self.problems if p.kind == "skipped"})


def _signature(tank_id, line_id, measured_at, values, extra) -> tuple:
    return (tank_id, line_id, measured_at, *(values.get(k) for k in VALUE_KEYS), json.dumps(extra or {}, sort_keys=True))


def _reading_signature(r: models.WaterReading) -> tuple:
    values = {k: getattr(r, k) for k in VALUE_KEYS if getattr(r, k) is not None}
    return _signature(r.tank_id, r.line_id, r.measured_at, values, r.extra)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _blank(cells: list[str]) -> bool:
    return all(not c.strip() for c in cells)


def _comment(cells: list[str]) -> bool:
    return bool(cells) and cells[0].lstrip().startswith("#")


def _records(text: str) -> list[tuple[int, list[str]]]:
    """Each row with its number as a spreadsheet shows it."""
    first = next((line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")), "")
    delimiter = max((",", ";", "\t"), key=first.count)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [(number, cells) for number, cells in enumerate(reader, start=1)]


def _columns(headers: list[str], body: list[list[str]]) -> list[Column]:
    columns: list[Column] = []
    taken: set[str] = set()
    for index, header in enumerate(headers):
        name = header.strip()
        kind, fahrenheit = field_for(name)
        column = Column(index=index, header=name, field=kind, fahrenheit=fahrenheit)
        if not name:
            column.note = "No header, so it was ignored."
        elif kind in taken:
            column.field, column.note = None, f"A second {LABELS[kind]} column, so it was ignored."
        elif kind is None:
            cells = [row[index] for row in body if index < len(row) and row[index].strip().lower() not in _EMPTY]
            numbers = 0
            for cell in cells:
                try:
                    parse_number(cell)
                    numbers += 1
                except ValueError:
                    pass
            if cells and numbers * 2 > len(cells):
                key = extra_key(name)
                while key in {c.extra_key for c in columns} or key in VALUE_KEYS:
                    key += "_2"
                column.field, column.extra_key = "extra", key
                column.note = f"Saved as {key}."
            else:
                column.note = "Not numbers, so it was ignored."
        if fahrenheit and column.field == "temp_c":
            column.note = "Read as °F and saved in °C."
        if column.field and column.field != "extra":
            taken.add(column.field)
        columns.append(column)
    return columns


def _limits(key: str, cfg: dict) -> tuple[float, float]:
    low, high = config.WATER_LIMITS[key]
    if key in PLAUSIBLE:
        plausible_low, plausible_high = cfg[PLAUSIBLE[key]]
        low, high = max(low, plausible_low), min(high, plausible_high)
    return low, high


def _trim(value: float) -> str:
    return f"{value:g}"


def check_value(key: str, value: float, cfg: dict) -> str | None:
    """Why a value can't be a reading, or None."""
    low, high = _limits(key, cfg)
    if low <= value <= high:
        return None
    return f"{LABELS[key]} {_trim(value)} is outside {_trim(low)} to {_trim(high)}, so it was left out."


def parse_log(data: bytes, session: Session, *, tank_id: str | None = None, line_id: str | None = None,
              now: datetime | None = None) -> Parsed:
    """Read a water log. `tank_id` or `line_id` is where every row was taken, for a file with no tank or line column."""
    now = now or datetime.now()
    cfg = settings_for(session.get(models.Hatchery, 1))
    records = [(n, cells) for n, cells in _records(_decode(data)) if not _blank(cells) and not _comment(cells)]
    if not records:
        raise WaterLogError("That file has no rows.")

    header_at = None
    for position, (_, cells) in enumerate(records[:HEADER_SEARCH_ROWS]):
        if any(field_for(c)[0] in ("datetime", "date") for c in cells):
            header_at = position
            break
    if header_at is None:
        raise WaterLogError("Couldn't find a header row with a Date column. The first row should name the columns.")
    body = records[header_at + 1:]
    if len(body) > config.WATER_LOG_MAX_ROWS:
        raise WaterLogError(f"That file has more than {config.WATER_LOG_MAX_ROWS:,} rows. Split it and import each part.")
    columns = _columns(records[header_at][1], [cells for _, cells in body])
    by_field = {c.field: c for c in columns if c.field and c.field != "extra"}
    extras = [c for c in columns if c.field == "extra"]
    if not any(k in by_field for k in VALUE_KEYS) and not extras:
        raise WaterLogError("Couldn't find a column of readings, such as Temp, Salinity, pH, Omega or DO.")

    places = Places(session)
    default_tank = default_line = None
    if tank_id:
        default_tank = places.tank(tank_id)
        if default_tank is None:
            raise WaterLogError(f"No tank called {tank_id}.")
    elif line_id:
        default_line = places.line(line_id)
        if default_line is None:
            raise WaterLogError(f"No line called {line_id}.")
    has_place = any(k in by_field for k in ("tank", "line", "place"))
    if not has_place and default_tank is None and default_line is None:
        raise WaterLogError("This file has no Tank or Line column. Pick the tank or line these readings are from.")

    parsed = Parsed(columns=columns)
    if "time" not in by_field and "datetime" not in by_field:
        parsed.notes.append("There's no time column, so readings are saved at 00:00 on their date.")

    def cell(row: list[str], kind: str) -> str:
        column = by_field.get(kind)
        return row[column.index].strip() if column and column.index < len(row) else ""

    tolerance = timedelta(seconds=config.FUTURE_SAMPLE_TOLERANCE_S)
    for number, cells in body:
        parsed.rows_read += 1

        def skip(reason: str, column: str | None = None, number=number) -> None:
            parsed.problems.append(Problem(number, column, reason, "skipped"))

        # When
        when_text = cell(cells, "datetime") or cell(cells, "date")
        when = parse_datetime(when_text) if when_text else None
        if when is None:
            skip(f"Couldn't read the date {when_text!r}." if when_text else "No date.", LABELS["date"])
            continue
        day, clock = when
        time_text = cell(cells, "time")
        if time_text:
            clock = parse_time(time_text)
            if clock is None:
                skip(f"Couldn't read the time {time_text!r}.", LABELS["time"])
                continue
        if clock is None and ("time" in by_field or "datetime" in by_field):
            parsed.problems.append(Problem(number, LABELS["time"], "No time, so it's saved at 00:00.", "note"))
        measured_at = datetime.combine(day, clock or time(0, 0))
        if measured_at - now > tolerance:
            skip("The date is in the future.", LABELS["date"])
            continue

        # Where. A row that names its tank also names the tank's line, so the tank is the place.
        row_tank, row_line = None, None
        tank_text, line_text, place_text = cell(cells, "tank"), cell(cells, "line"), cell(cells, "place")
        if tank_text:
            # Logs often note an intake reading in the tank column
            row_tank = places.tank(tank_text)
            row_line = None if row_tank else places.line(tank_text)
            if row_tank is None and row_line is None:
                skip(f"No tank called {tank_text!r}. Add it in Setup, then import again.", LABELS["tank"])
                continue
        elif line_text:
            row_line = places.line(line_text)
            if row_line is None:
                skip(f"No line called {line_text!r}. Add it in Setup, then import again.", LABELS["line"])
                continue
        elif place_text:
            row_tank = places.tank(place_text)
            row_line = None if row_tank else places.line(place_text)
            if row_tank is None and row_line is None:
                skip(f"No tank or line called {place_text!r}. Add it in Setup, then import again.", LABELS["place"])
                continue
        elif default_tank or default_line:
            row_tank, row_line = default_tank, default_line
        else:
            skip("No tank or line.", LABELS["tank"])
            continue

        # What
        values: dict[str, float] = {}
        extra: dict[str, float] = {}
        for column in columns:
            if column.field not in VALUE_KEYS and column.field != "extra":
                continue
            text = cells[column.index].strip() if column.index < len(cells) else ""
            try:
                value = parse_number(text)
            except ValueError:
                parsed.problems.append(Problem(number, column.header, f"{text!r} isn't a number, so it was left out.", "left_out"))
                continue
            if value is None:
                continue
            if column.field == "extra":
                extra[column.extra_key] = value
                continue
            if column.fahrenheit:
                value = round((value - 32) * 5 / 9, 2)
            problem = check_value(column.field, value, cfg)
            if problem:
                parsed.problems.append(Problem(number, column.header, problem, "left_out"))
                continue
            values[column.field] = value
        if not values and not extra:
            skip("No readings in this row.")
            continue
        parsed.rows.append(Row(number, row_tank, row_line, measured_at, values, extra))

    _mark_duplicates(parsed, session)
    return parsed


def _mark_duplicates(parsed: Parsed, session: Session) -> None:
    """A row already saved, or earlier in the same file, is a duplicate: importing a file twice saves nothing new."""
    if not parsed.rows:
        return
    times = [r.measured_at for r in parsed.rows]
    existing = session.exec(select(models.WaterReading).where(
        models.WaterReading.measured_at >= min(times), models.WaterReading.measured_at <= max(times)
    ))
    seen = {_reading_signature(r) for r in existing}
    for row in parsed.rows:
        signature = row.signature()
        row.duplicate = signature in seen
        seen.add(signature)


# ---------------------------------------------------------------- preview and commit


def _place_text(tank_id: str | None, line_id: str | None, line_names: dict[str, str]) -> str:
    return tank_id if tank_id else line_names.get(line_id or "", line_id or "")


def _row_view(row: Row, places: Places) -> dict:
    return {
        "row": row.row, "tank_id": row.tank_id, "line_id": row.line_id,
        "place_text": _place_text(row.tank_id, row.line_id, places.line_names),
        "measured_at": row.measured_at.isoformat(), **{k: row.values.get(k) for k in VALUE_KEYS},
        "extra": row.extra, "duplicate": row.duplicate,
    }


def _summary(parsed: Parsed) -> dict:
    order = {"skipped": 0, "left_out": 1, "note": 2}
    problems = sorted(parsed.problems, key=lambda p: (p.row, order[p.kind]))
    return {
        "rows_read": parsed.rows_read,
        "rows_ready": len(parsed.new_rows),
        "rows_skipped": parsed.skipped_rows,
        "duplicates": sum(1 for r in parsed.rows if r.duplicate),
        "cells_left_out": sum(1 for p in parsed.problems if p.kind == "left_out"),
        "problems": [
            {"row": p.row, "column": p.column, "message": p.message, "kind": p.kind} for p in problems[:MAX_PROBLEMS]
        ],
        "more_problems": max(len(problems) - MAX_PROBLEMS, 0),
        "notes": parsed.notes,
    }


def preview(session: Session, data: bytes, *, tank_id: str | None = None, line_id: str | None = None) -> dict:
    """What an import would save, without saving anything."""
    parsed = parse_log(data, session, tank_id=tank_id, line_id=line_id)
    places = Places(session)
    return _summary(parsed) | {
        "columns": [
            {"header": c.header, "field": c.field, "label": LABELS.get(c.field or "", c.extra_key), "note": c.note}
            for c in parsed.columns
        ],
        "rows": [_row_view(r, places) for r in parsed.rows[: config.WATER_LOG_PREVIEW_ROWS]],
    }


def commit(session: Session, data: bytes, filename: str | None, *, tank_id: str | None = None,
           line_id: str | None = None) -> dict:
    """Save the rows `preview` showed as ready. Saves nothing, and makes no import to undo, when every row is a duplicate."""
    parsed = parse_log(data, session, tank_id=tank_id, line_id=line_id)
    hatchery = session.get(models.Hatchery, 1)
    rows = parsed.new_rows
    record = None
    if rows:
        record = models.WaterImport(
            filename=(filename or "water log.csv")[:200], imported_at=datetime.now().replace(microsecond=0),
            imported_by=hatchery.user_name if hatchery else None, rows_read=parsed.rows_read, rows_saved=len(rows),
            rows_skipped=parsed.skipped_rows,
        )
        session.add(record)
        session.flush()
        for row in rows:
            session.add(models.WaterReading(
                tank_id=row.tank_id, line_id=row.line_id, measured_at=row.measured_at, extra=row.extra or None,
                source="csv", import_id=record.id, created_by=record.imported_by, **row.values,
            ))
        session.commit()
    return _summary(parsed) | {"import_id": record.id if record else None, "rows_saved": len(rows)}


def undo_import(session: Session, import_id: int) -> bool:
    """Delete an import and every reading it saved. False when there's no such import."""
    record = session.get(models.WaterImport, import_id)
    if record is None:
        return False
    for reading in session.exec(select(models.WaterReading).where(models.WaterReading.import_id == import_id)):
        session.delete(reading)
    session.flush()
    session.delete(record)
    session.commit()
    return True


# ---------------------------------------------------------------- one reading at a time


def reading_view(reading: models.WaterReading, line_names: dict[str, str], now: datetime) -> dict:
    return {
        "id": reading.id, "tank_id": reading.tank_id, "line_id": reading.line_id,
        "place_text": _place_text(reading.tank_id, reading.line_id, line_names),
        "measured_at": reading.measured_at.isoformat(), "when_text": fmt_when(reading.measured_at, now),
        **{k: getattr(reading, k) for k in VALUE_KEYS}, "extra": reading.extra or {}, "source": reading.source,
        "import_id": reading.import_id, "created_by": reading.created_by, "is_example": reading.is_example,
    }


def _line_names(session: Session) -> dict[str, str]:
    return {x.id: x.name for x in session.exec(select(models.Line))}


def add_reading(session: Session, *, tank_id: str | None, line_id: str | None, measured_at: datetime | None,
                values: dict[str, float | None], extra: dict[str, float] | None = None) -> dict:
    """Save one reading typed in by hand. The same reading saved twice stays one row."""
    if bool(tank_id) == bool(line_id):
        raise WaterLogError("Give a tank or a line, not both.")
    if tank_id and session.get(models.Tank, tank_id) is None:
        raise WaterLogError(f"No tank called {tank_id}.")
    if line_id and session.get(models.Line, line_id) is None:
        raise WaterLogError(f"No line called {line_id}.")
    now = datetime.now()
    if measured_at is not None and measured_at.tzinfo is not None:
        measured_at = measured_at.astimezone().replace(tzinfo=None)
    when = (measured_at or now).replace(microsecond=0)
    if (when - now).total_seconds() > config.FUTURE_SAMPLE_TOLERANCE_S:
        raise WaterLogError("Measured at can't be in the future.")
    cfg = settings_for(session.get(models.Hatchery, 1))
    kept = {k: v for k, v in values.items() if k in VALUE_KEYS and v is not None}
    for key, value in kept.items():
        problem = check_value(key, value, cfg)
        if problem:
            raise WaterLogError(problem.replace(", so it was left out", ""))
    extra = {extra_key(k): v for k, v in (extra or {}).items() if v is not None}
    if not kept and not extra:
        raise WaterLogError("Enter at least one reading.")

    signature = _signature(tank_id or None, line_id or None, when, kept, extra)
    for existing in session.exec(select(models.WaterReading).where(models.WaterReading.measured_at == when)):
        if _reading_signature(existing) == signature:
            return reading_view(existing, _line_names(session), now) | {"duplicate": True}
    hatchery = session.get(models.Hatchery, 1)
    reading = models.WaterReading(
        tank_id=tank_id or None, line_id=line_id or None, measured_at=when, extra=extra or None, source="manual",
        created_by=hatchery.user_name if hatchery else None, **kept,
    )
    session.add(reading)
    session.commit()
    session.refresh(reading)
    return reading_view(reading, _line_names(session), now) | {"duplicate": False}


def list_readings(session: Session, *, tank_id: str | None = None, line_id: str | None = None,
                  since: datetime | None = None, limit: int = 500) -> list[dict]:
    """Newest first. A tank's list includes the readings taken on its line, since those apply to it too."""
    statement = select(models.WaterReading)
    if tank_id:
        tank = session.get(models.Tank, tank_id)
        if tank is None:
            raise WaterLogError(f"No tank called {tank_id}.")
        on_tank = models.WaterReading.tank_id == tank_id
        statement = statement.where(or_(on_tank, models.WaterReading.line_id == tank.line_id) if tank.line_id else on_tank)
    elif line_id:
        statement = statement.where(models.WaterReading.line_id == line_id)
    if since is not None:
        statement = statement.where(models.WaterReading.measured_at >= since)
    statement = statement.order_by(models.WaterReading.measured_at.desc(), models.WaterReading.id.desc()).limit(limit)
    names, now = _line_names(session), datetime.now()
    return [reading_view(r, names, now) for r in session.exec(statement)]


def imports_view(session: Session) -> list[dict]:
    now = datetime.now()
    return [
        {
            "id": r.id, "filename": r.filename, "imported_at": r.imported_at.isoformat(),
            "when_text": fmt_when(r.imported_at, now), "imported_by": r.imported_by,
            "rows_read": r.rows_read, "rows_saved": r.rows_saved, "rows_skipped": r.rows_skipped,
        }
        for r in session.exec(select(models.WaterImport).order_by(models.WaterImport.imported_at.desc(), models.WaterImport.id.desc()))
    ]
