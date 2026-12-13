"""The water log: readings a hatchery already keeps, imported from a CSV or added one at a time.

Hatcheries log temperature, salinity, pH, Ω and oxygen per tank or per seawater line, often several times a day. Vibrio
and corrosive water can kill larvae within a day, faster than photos show it, so these readings count in the rules as
soon as they're saved. Importing is two steps: `preview` reads the file and writes nothing, `commit` saves it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from sqlmodel import Session, or_, select

from app import config, models
from app.rules.text import fmt_when
from app.services import sheets
from app.services.sheets import EMPTY as _EMPTY
from app.services.sheets import MissingYear, SheetError
from app.services.sheets import read_time as parse_time
from app.services.world import settings_for

VALUE_KEYS = ("temp_c", "salinity_ppt", "ph", "omega_arag", "do_mgl", "alkalinity_umol_kg")
LABELS = {
    "datetime": "Date and time", "date": "Date", "time": "Time", "tank": "Tank", "line": "Line", "place": "Tank or line",
    "year": "Year", "month": "Month", "day": "Day", "doy": "Day of year",
    "temp_c": "Temperature °C", "salinity_ppt": "Salinity ppt", "ph": "pH", "omega_arag": "Ω aragonite",
    "do_mgl": "Oxygen mg/L", "alkalinity_umol_kg": "Alkalinity µmol/kg",
}
# Which hatchery setting says a value is plausible seawater, on top of the hard limits every reading must meet
PLAUSIBLE = {
    "temp_c": "dose_valid_temp_c", "salinity_ppt": "dose_valid_salinity_ppt", "ph": "dose_valid_ph",
    "omega_arag": "dose_valid_omega", "alkalinity_umol_kg": "plausible_alkalinity_umol_kg",
}
MAX_PROBLEMS = 200
EXTRA_KEY_MAX_CHARS = 40
_NAME_WORDS = {"id", "no", "num", "number", "name", "code"}
_WHEN_WHERE = {"datetime", "date", "time", "tank", "line", "place", "year", "month", "day", "doy"}
# A time zone named in a date or time header: "time (UTC)", "Date Time GMT"
_UTC_WORDS = {"utc", "gmt", "z"}
# Quality-control flag columns, as sensor and archive files add beside each reading ("temp_qc", "pH flag")
_QC_WORDS = {"qc", "flag", "flags", "qartod", "qf"}
_QC_EXTRA_WORDS = {"agg", "primary", "secondary", "summary", "code"}
# QARTOD (1 pass, 2 not evaluated, 3 suspect, 4 fail, 9 missing) and WOCE (2 good, 3 questionable, 4 bad, 9 missing)
# agree on these, so a flag column holding only them can be used whichever it is
QC_KNOWN = {1, 2, 3, 4, 9}
QC_BAD = {4, 9}
QC_SUSPECT = 3
# Not readings: where a station is, or which one
_POSITION_WORDS = {"lat", "latitude", "lon", "long", "longitude"}
_STATION_WORDS = {"station", "site", "platform", "buoy", "sensor", "instrument", "serial"}
# A spread, not a reading: "Temp std dev", "Sal SD"
_SPREAD_WORDS = {"std", "sd", "stdev", "stddev", "dev", "error", "err", "se", "sem", "var", "variance"}
# "T1 temp", "Tank 3 pH", "L2 pH", "pH (Line 1)": a wide log's column for one place
_PLACE_IN_HEADER = re.compile(r"(?i)(?<![a-z0-9])((?:tank|line|intake|inlet|t|l)\s*[-#]?\s*\d{1,3}[a-z]?)(?![a-z0-9])")
_SLOT_IN_HEADER = re.compile(r"(?i)(?<![a-z0-9])(a\.?m\.?|p\.?m\.?|morning|afternoon|evening)(?![a-z0-9])")


class WaterLogError(SheetError):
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
    # A wide log names the place in the header ("T1 temp") and a twice-daily log the time ("Temp AM")
    place: str | None = None
    tank_id: str | None = None
    line_id: str | None = None
    slot: str | None = None  # am | pm
    decimal_comma: bool = True
    # A reading column and the column of quality flags for it point at each other
    qc: Column | None = field(default=None, repr=False, compare=False)
    qc_for: Column | None = field(default=None, repr=False, compare=False)

    def label(self, line_names: dict[str, str]) -> str | None:
        if self.field is None:
            return None
        if self.qc_for is not None:
            return f"Quality flags for {self.qc_for.label(line_names)}"
        label = LABELS.get(self.field, self.extra_key)
        if self.tank_id or self.line_id:
            label += f" at {_place_text(self.tank_id, self.line_id, line_names)}"
        return label + (f" ({self.slot.upper()})" if self.slot else "")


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
    if words & _QC_WORDS:
        return "qc", False
    when = [t for t in tokens if t not in _UTC_WORDS] or tokens  # "time (UTC)" is a time
    if set(when) == {"date", "time"} or when in (["datetime"], ["timestamp"], ["time", "stamp"], ["date", "and", "time"],
                                                 ["sampled", "at"], ["measured", "at"]):
        return "datetime", False
    if when in (["date"], ["day"], ["sample", "date"], ["log", "date"]):
        return "date", False
    if when in (["time"], ["sample", "time"], ["time", "of", "day"]):
        return "time", False
    if tokens in (["year"], ["yr"], ["yyyy"]):
        return "year", False
    if tokens in (["month"], ["mon"], ["mo"]):
        return "month", False
    if tokens in (["julian", "day"], ["doy"], ["day", "of", "year"], ["yday"], ["jday"], ["julian"]):
        return "doy", False
    if words & _POSITION_WORDS or (tokens[0] in _STATION_WORDS and set(tokens[1:]) <= _NAME_WORDS):
        return "position", False
    if tokens[0] == "tank" and set(tokens[1:]) <= _NAME_WORDS:
        return ("place", False) if tokens[1:] == ["line"] else ("tank", False)
    if words == {"tank", "line"} or tokens in (["place"], ["location"]):
        return "place", False
    rest = tokens[1:] if tokens[0] in ("seawater", "sw") else tokens
    if rest and rest[0] in ("line", "intake", "inlet") and set(rest[1:]) <= _NAME_WORDS:
        return "line", False
    if words & {"air", "calcite", "cal", "calc"} or words & _SPREAD_WORDS:
        return None, False
    if words & {"temp", "temperature", "tempc", "tempf", "celsius", "fahrenheit"} or tokens in (
            ["deg", "c"], ["deg", "f"], ["degc"], ["degf"], ["c"], ["f"]):
        return "temp_c", bool(words & {"f", "degf", "tempf", "fahrenheit"})
    if words & {"sal", "salinity", "ppt", "psu"}:
        return "salinity_ppt", False
    if tokens[0] in ("ph", "pht", "phtot", "phnbs", "phsws") or (
            "ph" in words and words & {"water", "seawater", "sw", "total", "scale", "reported"} and "mv" not in words):
        # "pH (NBS)", "pHT", "sea_water_ph_reported_on_total_scale"; never "pH mV", an electrode's raw voltage
        return ("ph", False) if "mv" not in words else (None, False)
    if any(t.startswith("omega") for t in tokens) or words & {"arag", "aragonite"}:
        return "omega_arag", False
    if tokens[0] in ("do", "o2", "oxygen") or words >= {"dissolved", "oxygen"} or words >= {"dissolved", "o2"}:
        if "%" in header or words & {"sat", "saturation", "pct", "percent", "umol", "um", "ml"}:
            return None, False
        return "do_mgl", False
    if words & {"alk", "alkalinity", "ta"} or tokens[0] == "at":  # "AT (µmol/kg)", as PANGAEA writes it
        if words & {"mg", "mgl", "caco3", "ppm", "meq", "dkh"}:
            return None, False
        return "alkalinity_umol_kg", False
    return None, False


# ---------------------------------------------------------------- cells


def parse_number(text: str) -> float | None:
    """A number, or None for an empty cell. Raises ValueError for anything else."""
    return sheets.read_number(text).value


def parse_date(text: str) -> date | None:
    """ISO (2026-12-10), US month first (12/10/2026, 12/10/26) or a month name (10-Dec-2026)."""
    try:
        return sheets.read_date(text)
    except MissingYear:
        return None


def parse_datetime(text: str) -> tuple[date, time | None] | None:
    """A date with or without a time, as one cell holds it."""
    try:
        return sheets.read_datetime(text)
    except MissingYear:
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
    source: dict = field(default_factory=dict)  # how the file was read: kind, sheet, delimiter, header rows
    dates: sheets.DateOrder = field(default_factory=lambda: sheets.DateOrder("mdy", "not_needed"))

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

def _split_header(header: str) -> tuple[str, str | None, str | None]:
    """"T1 Temp AM" -> ("Temp", "T1", "am"): what was measured, where, and at which reading of the day."""
    place = slot = None
    if match := _PLACE_IN_HEADER.search(header):
        place, header = match[1], f"{header[: match.start()]} {header[match.end():]}"
    if match := _SLOT_IN_HEADER.search(header):
        slot = "am" if match[1].lower().startswith(("a", "m")) else "pm"
        header = f"{header[: match.start()]} {header[match.end():]}"
    rest = re.sub(r"\(\s*\)|\[\s*\]", " ", header)
    return re.sub(r"^[\s@:,;/_-]+|[\s@:,;/_-]+$|\s+at$", "", re.sub(r"\s+", " ", rest).strip()), place, slot


def _place_label(text: str, places: Places) -> bool:
    """A cell over a group of columns that names a tank or line: "T1", "Tank 2", "Line 1"."""
    text = text.strip()
    if not re.search(r"[A-Za-z]", text) or not re.search(r"\d", text):
        return False
    return bool(_PLACE_IN_HEADER.fullmatch(text) or places.tank(text) or places.line(text))


def _mostly_numbers(cells: list[str], decimal_comma: bool) -> bool:
    filled = [c for c in cells if c.strip().lower() not in _EMPTY]
    numbers = 0
    for cell in filled:
        try:
            sheets.read_number(cell, decimal_comma=decimal_comma)
            numbers += 1
        except ValueError:
            pass
    return bool(filled) and numbers * 2 > len(filled)


def _columns(headers: list[str], body: list[list[str]], places: Places, delimiter: str | None) -> list[Column]:
    columns: list[Column] = []
    taken: set[tuple] = set()
    for index, header in enumerate(headers):
        name = header.strip()
        column = Column(index=index, header=name, field=None)
        columns.append(column)
        if not name:
            column.note = "No header, so it was ignored."
            continue
        cells = [row[index] for row in body if index < len(row)]
        column.decimal_comma = sheets.column_decimal_comma(cells, delimiter)
        kind, fahrenheit = field_for(name)
        if kind == "position":
            column.note = "Says where the samples were taken, not what was measured, so it was ignored."
            continue
        if kind == "qc":
            column.field = "qc"  # paired with its readings below, once every column is known
            continue
        if kind not in _WHEN_WHERE:
            measured, place, slot = _split_header(name)
            if place or slot:
                if not measured:
                    column.note = "Says where or when, but not what was measured, so it was ignored."
                    continue
                kind, fahrenheit = field_for(measured)
                if kind in _WHEN_WHERE:
                    column.note = "Couldn't tell what this column holds, so it was ignored."
                    continue
                column.place, column.slot = place, slot
                name = measured
            if place:
                column.tank_id = places.tank(place)
                column.line_id = None if column.tank_id else places.line(place)
                if column.tank_id is None and column.line_id is None:
                    column.note = f"No tank or line called {place!r}. Add it in Setup, then import again."
                    continue
        where = (column.tank_id, column.line_id, column.slot)
        column.field, column.fahrenheit = kind, fahrenheit
        if kind is not None and (kind, *where) in taken:
            column.field, column.note = None, f"A second {LABELS[kind]} column, so it was ignored."
        elif kind is None:
            if _mostly_numbers(cells, column.decimal_comma):
                key = extra_key(name)
                while (key, *where) in taken or key in VALUE_KEYS:
                    key += "_2"
                column.field, column.extra_key = "extra", key
                taken.add((key, *where))
                column.note = f"Saved as {key}."
            else:
                column.note = "Not numbers, so it was ignored."
        else:
            taken.add((kind, *where))
        if fahrenheit and column.field == "temp_c":
            column.note = "Read as °F and saved in °C."
        if column.field in (*VALUE_KEYS, "extra") and column.decimal_comma and any(
                re.search(r"\d,\d", c) for c in cells):
            column.note = " ".join(filter(None, [column.note, "Decimal commas read as points."]))
    for column in columns:
        if column.field == "qc":
            _pair_flags(column, columns, [row[column.index] for row in body if column.index < len(row)])
    return columns


def _flag_words(header: str) -> list[str]:
    return [t for t in _tokens(header) if t not in _QC_WORDS | _QC_EXTRA_WORDS]


def _pair_flags(flags: Column, columns: list[Column], cells: list[str]) -> None:
    """Match "temp_qc" to "temp (°C)", and use it only when it holds the flags QARTOD and WOCE share."""
    name = _flag_words(flags.header)
    readings = [c for c in columns if c.field in (*VALUE_KEYS, "extra") and c.qc is None]
    exact = [c for c in readings if _tokens(c.header) == name]
    begins = [c for c in readings if name and _tokens(c.header)[: len(name)] == name]
    target = exact[0] if len(exact) == 1 else begins[0] if len(begins) == 1 else None
    flags.field = None
    if target is None:
        flags.note = "Quality flags for a column it couldn't match, so they weren't used."
        return
    for cell in cells:
        try:
            value = sheets.read_number(cell).value
        except ValueError:
            value = -1.0
        if value is not None and value not in QC_KNOWN:
            flags.note = (f"Quality flags for {target.header}, but not the usual 1 to 4 and 9 (such as "
                          f"{cell.strip()!r}), so they weren't used.")
            return
    flags.field, flags.qc_for, target.qc = "qc", target, flags
    flags.note = "A value flagged 4 (failed) or 9 (missing) is left out; one flagged 3 (suspect) is kept."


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


def _table(data: bytes, filename: str | None, sheet: str | None) -> sheets.Table:
    try:
        return sheets.read_table(data, filename, sheet)
    except SheetError as error:
        raise WaterLogError(str(error)) from None


def _is_header(cells: list[str]) -> bool:
    """A header names a date column and at least one more. A title row such as "Date: November" names neither."""
    kinds = [field_for(c)[0] for c in cells if c.strip()]
    return len(kinds) >= 2 and any(k in ("datetime", "date") for k in kinds)


def _is_sensor_header(cells: list[str]) -> bool:
    """A logger's or data archive's header, tried when no row names a date: a "time" column that holds the whole
    timestamp (ERDDAP), or the year beside the day of the year. It must also name a reading."""
    kinds = {field_for(c)[0] for c in cells if c.strip()}
    return bool(kinds & set(VALUE_KEYS)) and ("time" in kinds or {"year", "doy"} <= kinds)


def _says_utc(column: Column | None) -> bool:
    return column is not None and bool(set(_tokens(column.header)) & _UTC_WORDS)


def _full_timestamps(cells: list[str]) -> bool:
    """Whether a column called "time" holds dates too, as "2018-07-01T00:20:00Z"."""
    filled = [c for c in cells if c.strip()][: config.SHEET_SNIFF_LINES]
    dated = 0
    for text in filled:
        try:
            when = sheets.read_datetime(text)
        except MissingYear:
            when = None
        dated += when is not None
    return bool(filled) and dated * 2 > len(filled)


def _whole_number(text: str) -> int | None:
    value = sheets.read_number(text).value
    if value is None or value != int(value):
        raise ValueError(text)
    return int(value)


def parse_log(data: bytes, session: Session, *, tank_id: str | None = None, line_id: str | None = None,
              now: datetime | None = None, filename: str | None = None, sheet: str | None = None,
              date_order: str | None = None) -> Parsed:
    """Read a water log. `tank_id` or `line_id` is where every row was taken, for a file with no tank or line column.
    `sheet` picks a workbook's sheet and `date_order` how to read 03/04/2026, when the file alone can't say."""
    now = now or datetime.now()
    cfg = settings_for(session.get(models.Hatchery, 1))
    table = _table(data, filename, sheet)
    records = sheets.content_rows(table)
    if not records:
        raise WaterLogError("That file has no rows." if table.kind == "csv" else f"The sheet {table.sheet!r} is empty.")

    places = Places(session)
    header = sheets.find_header(records, _is_header, is_group=lambda text: _place_label(text, places))
    if header is None:
        header = sheets.find_header(records, _is_sensor_header)
    if header is None:
        raise WaterLogError("Couldn't find a header row with a Date column. A row near the top should name the columns.")
    body = records[header.body_start:]
    if len(body) > config.WATER_LOG_MAX_ROWS:
        raise WaterLogError(f"That file has more than {config.WATER_LOG_MAX_ROWS:,} rows. Split it and import each part.")
    columns = _columns(header.cells, [cells for _, cells in body], places, table.delimiter)
    by_field = {c.field: c for c in columns if c.field in _WHEN_WHERE}
    readings = [c for c in columns if c.field in (*VALUE_KEYS, "extra")]
    if not readings:
        raise WaterLogError("Couldn't find a column of readings, such as Temp, Salinity, pH, Omega or DO.")

    default_tank = default_line = None
    if tank_id:
        default_tank = places.tank(tank_id)
        if default_tank is None:
            raise WaterLogError(f"No tank called {tank_id}.")
    elif line_id:
        default_line = places.line(line_id)
        if default_line is None:
            raise WaterLogError(f"No line called {line_id}.")
    has_place = any(k in by_field for k in ("tank", "line", "place")) or default_tank or default_line
    unplaced = [c for c in readings if not (c.tank_id or c.line_id)]
    if not has_place and len(unplaced) == len(readings):
        raise WaterLogError("This file has no Tank or Line column. Pick the tank or line these readings are from.")
    if not has_place:
        # A wide log's shared column, such as the intake's salinity, says no place of its own
        for column in unplaced:
            column.field, column.note = None, "Doesn't say which tank or line, so it was ignored. Pick one above to use it."
        readings = [c for c in readings if c.field]

    # A data archive splits the date into year, month and day columns, or gives the day of the year
    parts = None
    day_column = by_field.get("date")
    if "datetime" not in by_field and "year" in by_field:
        is_day = day_column is not None and [t for t in _tokens(day_column.header) if t not in _UTC_WORDS] == ["day"]
        if "month" in by_field and is_day:
            parts = "ymd"
            day_column.field = "day"
            by_field["day"] = by_field.pop("date")
        elif "doy" in by_field and day_column is None:
            parts = "doy"
    used = {"ymd": {"year", "month"}, "doy": {"year", "doy"}}.get(parts or "", set())
    for kind in ("year", "month", "doy"):
        unused = by_field.get(kind)
        if unused is not None and kind not in used:
            unused.field = None
            unused.note = ("Not needed: the year, month and day columns give the date." if parts else
                           "Gives only part of the date, so it was ignored.")
            del by_field[kind]
    # ERDDAP calls its timestamp column "time"
    clock_column = by_field.get("time")
    if parts is None and "datetime" not in by_field and "date" not in by_field and clock_column is not None and (
            _full_timestamps([cells[clock_column.index] for _, cells in body if clock_column.index < len(cells)])):
        clock_column.field = "datetime"
        by_field["datetime"] = by_field.pop("time")

    date_column = by_field.get("datetime") or by_field.get("date")
    if date_column is None and parts is None:
        raise WaterLogError("Couldn't find a header row with a Date column. A row near the top should name the columns.")
    date_cells = [] if parts else [cells[date_column.index] for _, cells in body if date_column.index < len(cells)]
    try:
        dates = sheets.detect_order(date_cells, None if parts else date_order)
    except SheetError as error:
        raise WaterLogError(str(error)) from None
    titles = [c for n, cells in records if n in header.before for c in cells]
    year = sheets.season_year([*titles, table.sheet or "", filename or ""]) or sheets.full_date_year(date_cells)
    utc = _says_utc(date_column) or _says_utc(by_field.get("time"))

    parsed = Parsed(columns=columns, source=table.view(header), dates=dates)
    parsed.notes.extend(sheets.header_notes(header))
    if parts == "ymd":
        parsed.notes.append("Dates are put together from the year, month and day columns.")
    elif parts == "doy":
        parsed.notes.append("Dates are put together from the year and the day of the year (1 is January 1)"
                            + ("." if "time" in by_field else ", and its fraction gives the time."))
    if utc:
        zone = datetime.now().astimezone().tzname()
        parsed.notes.append(f"Times are in UTC, as the header says, and are saved in this computer's time ({zone}).")
    tally: dict[str, int] = {"missing": 0, "suspect": 0}
    groups: dict[tuple, list[Column]] = {}
    for column in readings:
        groups.setdefault((column.tank_id, column.line_id, column.slot), []).append(column)
    slot_times = {"am": time(*config.WATER_LOG_AM_TIME), "pm": time(*config.WATER_LOG_PM_TIME)}
    if any(c.slot for c in readings):
        parsed.notes.append(f"AM and PM columns are saved at {slot_times['am']:%H:%M} and {slot_times['pm']:%H:%M} "
                            "on their date.")
    if "time" not in by_field and "datetime" not in by_field and parts != "doy" and any(not c.slot for c in readings):
        parsed.notes.append("There's no time column, so readings are saved at 00:00 on their date.")

    def cell(row: list[str], kind: str) -> str:
        column = by_field.get(kind)
        return row[column.index].strip() if column and column.index < len(row) else ""

    tolerance = timedelta(seconds=config.FUTURE_SAMPLE_TOLERANCE_S)
    for number, cells in body:
        parsed.rows_read += 1

        def problem(reason: str, column: str | None = None, kind: str = "skipped", number=number) -> None:
            parsed.problems.append(Problem(number, column, reason, kind))

        # When
        when_text = cell(cells, "datetime") or cell(cells, "date")
        if parts:
            when = _composed_date(parts, cell(cells, "year"), cell(cells, "month"), cell(cells, "day"),
                                  cell(cells, "doy"), with_clock="time" not in by_field)
            if isinstance(when, str):
                problem(when, LABELS["date"])
                continue
        else:
            try:
                when = sheets.read_datetime(when_text, dates.order, year) if when_text else None
            except MissingYear:
                problem(f"{when_text!r} has no year, and the file doesn't say which season it is. Add the year, or a "
                        "title such as '2026 season' above the header.", LABELS["date"])
                continue
            if when is None:
                problem(f"Couldn't read the date {when_text!r}." if when_text else "No date.", LABELS["date"])
                continue
        day, clock = when
        time_text = cell(cells, "time")
        if time_text:
            clock = parse_time(time_text)
            if clock is None:
                problem(f"Couldn't read the time {time_text!r}.", LABELS["time"])
                continue

        # Where. A row that names its tank also names the tank's line, so the tank is the place.
        row_tank, row_line = default_tank, default_line
        tank_text, line_text, place_text = cell(cells, "tank"), cell(cells, "line"), cell(cells, "place")
        if tank_text:
            # Logs often note an intake reading in the tank column
            row_tank = places.tank(tank_text)
            row_line = None if row_tank else places.line(tank_text)
            if row_tank is None and row_line is None:
                problem(f"No tank called {tank_text!r}. Add it in Setup, then import again.", LABELS["tank"])
                continue
        elif line_text:
            row_tank, row_line = None, places.line(line_text)
            if row_line is None:
                problem(f"No line called {line_text!r}. Add it in Setup, then import again.", LABELS["line"])
                continue
        elif place_text:
            row_tank = places.tank(place_text)
            row_line = None if row_tank else places.line(place_text)
            if row_tank is None and row_line is None:
                problem(f"No tank or line called {place_text!r}. Add it in Setup, then import again.", LABELS["place"])
                continue
        elif any(k in by_field for k in ("tank", "line", "place")) and not (default_tank or default_line) and any(
                not (tank or line) for tank, line, _ in groups):
            problem("No tank or line.", LABELS["tank"])
            continue

        # What, for each place and time the row holds a reading for
        saved = future = False
        shift = utc and clock is not None and not re.search(r"(?:Z|[+-]\d\d:?\d\d)$", when_text)
        for (group_tank, group_line, slot), group in groups.items():
            at = slot_times[slot] if slot else clock
            measured_at = datetime.combine(day, at or time(0, 0))
            if shift and not slot:
                measured_at = measured_at.replace(tzinfo=UTC).astimezone().replace(tzinfo=None)
            values, extra = _read_values(group, cells, cfg, problem, tally)
            if not values and not extra:
                continue
            if measured_at - now > tolerance:
                future = True
                continue
            if at is None and ("time" in by_field or "datetime" in by_field):
                problem("No time, so it's saved at 00:00.", LABELS["time"], "note")
            tank, line = (group_tank, group_line) if (group_tank or group_line) else (row_tank, row_line)
            parsed.rows.append(Row(number, tank, line, measured_at, values, extra))
            saved = True
        if future:
            problem("The date is in the future.", LABELS["date"])
        elif not saved:
            problem("No readings in this row.")

    if missing := tally["missing"]:
        parsed.notes.append(f"{missing:,} {'cell' if missing == 1 else 'cells'} held a missing-value code such as -999 "
                            "or -9999, read as no reading.")
    if suspect := tally["suspect"]:
        parsed.notes.append("1 value the file flags 3 (suspect) was kept." if suspect == 1 else
                            f"{suspect:,} values the file flags 3 (suspect) were kept.")
    _mark_duplicates(parsed, session)
    return parsed


def _composed_date(parts: str, year_text: str, month_text: str, day_text: str, doy_text: str, *,
                   with_clock: bool) -> tuple[date, time | None] | str:
    """The date from a year, month and day column, or from a year and day-of-year column, or why it can't be read."""
    try:
        year = _whole_number(year_text)
        if parts == "ymd":
            month, day = _whole_number(month_text), _whole_number(day_text)
            if year is None or month is None or day is None:
                return "No date: the year, month or day is empty."
            return date(year, month, day), None
        doy = sheets.read_number(doy_text).value
        if year is None or doy is None:
            return "No date: the year or the day of the year is empty."
        if not 1 <= doy < 367:
            raise ValueError(doy_text)
        start = datetime(year, 1, 1) + timedelta(days=doy - 1)
        if start.year != year:
            raise ValueError(doy_text)
        if not with_clock:
            return start.date(), None
        at = (start + timedelta(microseconds=500_000)).replace(microsecond=0)  # to the nearest second
        return (at.date(), at.time()) if at.date() == start.date() else (start.date(), time(23, 59, 59))
    except (ValueError, OverflowError):
        if parts == "ymd":
            return f"Couldn't read the date from year {year_text!r}, month {month_text!r} and day {day_text!r}."
        return f"Couldn't read the date from year {year_text!r} and day of the year {doy_text!r}."


def _read_values(columns: list[Column], cells: list[str], cfg: dict, problem,
                 tally: dict[str, int] | None = None) -> tuple[dict, dict]:
    values: dict[str, float] = {}
    extra: dict[str, float] = {}
    tally = tally if tally is not None else {"missing": 0, "suspect": 0}
    for column in columns:
        text = cells[column.index].strip() if column.index < len(cells) else ""
        try:
            number = sheets.read_number(text, decimal_comma=column.decimal_comma)
        except ValueError:
            problem(f"{text!r} isn't a number, so it was left out.", column.header, "left_out")
            continue
        if number.flag == "missing":
            tally["missing"] += 1
        if number.value is None:
            continue
        if column.qc is not None:
            flag_text = cells[column.qc.index].strip() if column.qc.index < len(cells) else ""
            flag = sheets.read_number(flag_text).value if flag_text else None
            if flag in QC_BAD:
                problem(f"{text!r} is flagged {int(flag)} ({'missing' if flag == 9 else 'failed'}) in "
                        f"{column.qc.header}, so it was left out.", column.header, "left_out")
                continue
            if flag == QC_SUSPECT:
                tally["suspect"] += 1
        value = number.value
        if column.field == "extra":
            extra[column.extra_key] = value
        else:
            says_fahrenheit = sheets.unit_says_fahrenheit(number.unit) if column.field == "temp_c" else None
            if says_fahrenheit is not None and says_fahrenheit != column.fahrenheit:
                units = ("°F", "°C") if says_fahrenheit else ("°C", "°F")
                problem(f"{text!r} is in {units[0]} but the column is in {units[1]}, so it was left out.", column.header,
                        "left_out")
                continue
            if column.fahrenheit:
                value = round((value - 32) * 5 / 9, 2)
            reason = check_value(column.field, value, cfg)
            if reason:
                problem(reason, column.header, "left_out")
                continue
            values[column.field] = value
        if note := number.note(text):
            problem(note, column.header, "note")
    return values, extra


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


def preview(session: Session, data: bytes, *, tank_id: str | None = None, line_id: str | None = None,
            filename: str | None = None, sheet: str | None = None, date_order: str | None = None) -> dict:
    """What an import would save, without saving anything."""
    parsed = parse_log(data, session, tank_id=tank_id, line_id=line_id, filename=filename, sheet=sheet,
                       date_order=date_order)
    places = Places(session)
    return _summary(parsed) | {
        "source": parsed.source, **parsed.dates.view(),
        "columns": [
            {"header": c.header, "field": c.field, "label": c.label(places.line_names), "note": c.note}
            for c in parsed.columns
        ],
        "rows": [_row_view(r, places) for r in parsed.rows[: config.WATER_LOG_PREVIEW_ROWS]],
    }


def commit(session: Session, data: bytes, filename: str | None, *, tank_id: str | None = None,
           line_id: str | None = None, sheet: str | None = None, date_order: str | None = None) -> dict:
    """Save the rows `preview` showed as ready. Saves nothing, and makes no import to undo, when every row is a duplicate."""
    parsed = parse_log(data, session, tank_id=tank_id, line_id=line_id, filename=filename, sheet=sheet,
                       date_order=date_order)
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
