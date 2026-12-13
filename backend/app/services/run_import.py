"""Past-season run sheets: one row per larval run, as a hatchery keeps them in a spreadsheet.

The same two steps as the water log: `preview` reads the file and writes nothing, `commit` saves it, and an import can
be undone. Sheets like this are rough: headers vary, dates come in several formats, and the outcome is a word someone
typed. Every row that can't be read says why, and nothing is guessed silently.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from app import config, models
from app.rules import lab as lab_rules
from app.rules.text import fmt_when
from app.services import run_records, sheets
from app.services.setup import tank_blocker
from app.services.sheets import EMPTY as _EMPTY
from app.services.sheets import MissingYear, SheetError
from app.services.water_log import _NAME_WORDS, Places, Problem, _place_key, _tokens, extra_key

FIELD_LABELS = {
    "code": "Run", "tank": "Tank", "spawn_date": "Spawn date", "end_date": "End date", "broodstock": "Broodstock",
    "stocked": "Stocked", "set_count": "Set or eyed", "result": "Outcome", "crash_day": "Crash day", "algae": "Algae fed",
    "note": "Note", "species": "Species", "bacteria": "Bacteria count", "algae_lipid": "Algae lipid %",
    "algae_protein": "Algae protein %", "algae_carb": "Algae carbohydrate %", "feeding_stopped": "Stopped feeding",
    "stalled": "Stalled", "gutballs": "Gutballs",
}
# Fields a sheet may have more than one column for: each bacteria column is its own test
MANY_COLUMNS = {"bacteria"}
PCT_COLUMNS = {"algae_lipid": "lipid_pct", "algae_protein": "protein_pct", "algae_carb": "carb_pct"}
MAX_PROBLEMS = 200
NOTE_MAX_CHARS = 1000

# Words a sheet uses for how a run went: (result, outcome). The outcome is set only when the word says how it ended.
RESULT_WORDS: dict[str, tuple[str, str | None]] = {
    "good": ("good", None), "ok": ("good", None), "okay": ("good", None), "fine": ("good", None), "great": ("good", None),
    "normal": ("good", None), "set well": ("good", "moved_to_setting"), "set": ("good", "moved_to_setting"),
    "moved to setting": ("good", "moved_to_setting"), "to setting": ("good", "moved_to_setting"),
    "eyed": ("good", "moved_to_setting"), "harvested": ("good", "harvested"),
    "set ok": ("good", "moved_to_setting"), "set good": ("good", "moved_to_setting"),
    "set fine": ("good", "moved_to_setting"), "good set": ("good", "moved_to_setting"),
    "poor": ("poor", None), "slow": ("poor", None), "weak": ("poor", None), "low set": ("poor", None),
    "bad": ("poor", None), "poor set": ("poor", None), "set poor": ("poor", None), "set low": ("poor", None),
    "crash": ("crashed", "crashed"), "crashed": ("crashed", "crashed"), "died": ("crashed", "crashed"),
    "die off": ("crashed", "crashed"), "dieoff": ("crashed", "crashed"), "lost": ("crashed", "crashed"),
    "dead": ("crashed", "crashed"), "all dead": ("crashed", "crashed"),
    "failed": ("crashed", None), "fail": ("crashed", None),
    "dumped": ("crashed", "discarded"), "dump": ("crashed", "discarded"), "discarded": ("crashed", "discarded"),
    "discard": ("crashed", "discarded"), "tossed": ("crashed", "discarded"),
    # "D/C": discarded (some sheets mean discontinued; either way the run was ended early)
    "d c": ("crashed", "discarded"), "dc": ("crashed", "discarded"),
}
_NEGATIONS = {"no", "not", "never", "without"}
RESULT_TEXT = {"good": "Good", "poor": "Poor", "crashed": "Crashed"}


class RunSheetError(SheetError):
    """Something about the file the user can fix. Becomes a 422 with this message."""


# ---------------------------------------------------------------- columns


def new_tank_id(text: str) -> str:
    """The id a tank named in a sheet gets: "Tank 7" becomes "7", as the water log reads it."""
    return (re.sub(r"(?i)^tank\s*", "", text.strip()) or text.strip())[:40]


def tank_key(text: str) -> str:
    return _place_key(new_tank_id(text))


def run_field_for(header: str) -> str | None:
    """What a run-sheet header names. Anything else is kept under its own name."""
    tokens = _tokens(header)
    words = set(tokens)
    if not tokens:
        return None
    if tokens in (["run"], ["batch"], ["lot"], ["code"], ["id"]) or (
            tokens[0] in ("run", "batch", "lot") and set(tokens[1:]) <= _NAME_WORDS):
        return "code"
    if tokens[0] == "tank" and set(tokens[1:]) <= _NAME_WORDS:
        return "tank"
    if words & {"crash", "crashed"} and words & {"day", "days"}:
        return "crash_day"
    # Before algae and feed, so "Algae lipid %" and "Feeding stopped" aren't taken for what was fed
    if words & {"gutball", "gutballs"} or ("gut" in words and words & {"ball", "balls"}):
        return "gutballs"
    if (words & {"feeding", "feed", "eating"} and words & {"stopped", "stop", "stops", "off"}) or (
            "empty" in words and words & {"gut", "guts"}) or tokens[:2] == ["not", "feeding"]:
        return "feeding_stopped"
    if words & {"stalled", "stall", "stalling", "arrested"}:
        return "stalled"
    if words & {"lipid", "lipids"}:
        return "algae_lipid"
    if words & {"protein", "proteins"}:
        return "algae_protein"
    if words & {"carb", "carbs", "carbohydrate", "carbohydrates"}:
        return "algae_carb"
    if words & {"vibrio", "tcbs", "bacteria", "bacterial", "cfu", "hpc", "tpc"} or "marine agar" in " ".join(tokens):
        return "bacteria"
    if words & {"spawn", "spawned", "spawning", "fert", "fertilized", "fertilised", "fertilization", "fertilisation"} or (
            tokens in (["start"], ["start", "date"], ["started"], ["date", "started"])):
        if words & {"count", "number", "eggs", "females", "males"}:
            return None
        return "spawn_date"
    if words & {"end", "ended", "closed", "finished"} or (
            words & {"dumped", "discarded", "harvested", "dump", "harvest", "set"} and words & {"on", "date"}):
        return "end_date"
    if words & {"broodstock", "brood", "broodstocks", "parents", "spawners", "origin"} or tokens == ["source"]:
        return "broodstock"
    if tokens[0] in ("set", "eyed", "eyes") or tokens in (["larvae", "set"], ["final", "set"], ["spat"]):
        return "set_count"
    if words & {"stocked", "stocking", "stock"} or tokens in (["eggs"], ["larvae"], ["d", "larvae"]):
        return "stocked"
    if words & {"outcome", "result", "results", "status"} or tokens == ["how", "it", "went"]:
        return "result"
    if words & {"algae", "feed", "feeds", "diet", "fed"}:
        return "algae"
    if words & {"note", "notes", "comment", "comments", "remarks"}:
        return "note"
    if tokens == ["species"]:
        return "species"
    return None


@dataclass
class Column:
    index: int
    header: str
    field: str | None  # None: ignored; "extra": kept under extra_key
    extra_key: str | None = None
    numeric: bool = False
    note: str | None = None
    decimal_comma: bool = True


def _mostly_numbers(cells: list[str], decimal_comma: bool = True) -> bool:
    filled = [c for c in cells if c.strip().lower() not in _EMPTY]
    numbers = 0
    for cell in filled:
        try:
            sheets.read_number(cell, decimal_comma=decimal_comma)
            numbers += 1
        except ValueError:
            pass
    return bool(filled) and numbers * 2 > len(filled)


def _columns(headers: list[str], body: list[list[str]], delimiter: str | None = None) -> list[Column]:
    columns: list[Column] = []
    taken: set[str] = set()
    keys: set[str] = set()
    for index, header in enumerate(headers):
        name = header.strip()
        cells = [row[index] for row in body if index < len(row)]
        kind = run_field_for(name)
        column = Column(index=index, header=name, field=kind, decimal_comma=sheets.column_decimal_comma(cells, delimiter))
        # A second outcome or date column often says something the first doesn't, so it's kept, not dropped
        second = bool(name) and kind in taken and kind not in MANY_COLUMNS
        if not name:
            column.field, column.note = None, "No header, so it was ignored."
        elif second:
            column.field = None
        elif kind == "algae" and _mostly_numbers(cells, column.decimal_comma):
            kind = column.field = None  # an amount of feed, not what was fed: kept as a number below
        if column.field is None and name:
            key = extra_key(name)
            while key in keys:
                key += "_2"
            keys.add(key)
            column.field, column.extra_key = "extra", key
            column.numeric = _mostly_numbers(cells, column.decimal_comma)
            kept = f"kept as {key} ({'numbers' if column.numeric else 'text'})"
            column.note = f"A second {FIELD_LABELS[kind]} column, so it was {kept}." if second else f"K{kept[1:]}."
        if column.field and column.field not in ("extra", *MANY_COLUMNS):
            taken.add(column.field)
        columns.append(column)
    return columns


# ---------------------------------------------------------------- cells


_SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "mil": 1e6, "mill": 1e6, "million": 1e6, "millions": 1e6,
           "mio": 1e6, "b": 1e9, "billion": 1e9}


def read_count(text: str, decimal_comma: bool = False) -> sheets.Number:
    """A count as sheets write one: 12000000, 12,000,000, 12.000.000, 12M, 12 mil, 1.2e7, 850k, "~1.2M".
    Value None for an empty cell; ValueError for anything else."""
    raw = text.strip()
    if raw.lower() in _EMPTY:
        return sheets.Number(None)
    raw, flag = sheets.strip_marks(raw)
    match = re.fullmatch(r"([-+]?[\d.,' ]*\d(?:[eE][-+]?\d+)?)\s*([a-zA-Z]*)\.?", raw)
    if not match or (match[2] and match[2].lower() not in _SCALES):
        raise ValueError(text)
    number = match[1].replace(" ", "")
    # Counts are whole, so "1,200" is twelve hundred even where a comma is the decimal mark
    if re.fullmatch(r"\d{1,3}(,\d{3})+", number):
        number = number.replace(",", "")
    value = sheets.to_float(number, decimal_comma) * _SCALES.get(match[2].lower(), 1.0)
    if value < 0 or value == float("inf"):
        raise ValueError(text)
    return sheets.Number(float(round(value)), flag)


def parse_count(text: str, decimal_comma: bool = False) -> int | None:
    """1200000, 1,200,000, 1.2M, 12 mil, 850k, 1.2e6. None for an empty cell; ValueError otherwise."""
    value = read_count(text, decimal_comma).value
    return None if value is None else int(value)


def parse_day(text: str) -> int | None:
    """"9", "day 9", "d9", "9 days"."""
    raw = text.strip().lower()
    if raw in _EMPTY:
        return None
    match = re.fullmatch(r"(?:day|d)?\s*(\d{1,3})(?:\s*days?)?", raw)
    if not match:
        raise ValueError(text)
    return int(match[1])


_SIGN_BLANK = {"", "-", "--", "—", "–", "n/a", "na", "?", "not checked", "not recorded"}
_SIGN_NO = {"no", "n", "none", "not seen", "neg", "negative", "false", "absent", "nil"}
_SIGN_YES = r"(?:yes|y|x|seen|true|present|pos|positive|\+|✓|✔)"


def read_sign(text: str) -> tuple[bool | None, int | None]:
    """A microscope sign as staff note it: (seen, day). "yes", "x" -> (True, None); "day 4", "d4", "4", "yes d4" ->
    (True, 4); "no" -> (False, None); blank -> (None, None). ValueError for anything else."""
    raw = re.sub(r"\s+", " ", text.strip().lower())
    if raw in _SIGN_BLANK:
        return None, None
    if raw in _SIGN_NO:
        return False, None
    match = re.fullmatch(rf"({_SIGN_YES})?[\s,:;(-]*(?:(?:day|d)\s*(\d{{1,3}})|(\d{{1,3}})(?:\s*days?)?)?\s*\)?", raw)
    if not match or not any(match.groups()):
        raise ValueError(text)
    day = match[2] or match[3]
    return True, int(day) if day else None


def crash_day_in(text: str) -> int | None:
    """The day an outcome such as "dumped day 9" or "crash d7" says the run ended on."""
    match = re.search(r"(?i)(?<![a-z])(?:day|d)\s*(\d{1,3})(?!\d)|(?<!\d)(\d{1,3})\s*days?(?![a-z])", text)
    return int(match[1] or match[2]) if match else None


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", text.lower().replace("-", " "))).strip()


def read_result(text: str) -> tuple[str, str | None, str | None] | None:
    """(result, outcome, note) for a word like "crashed d9", "set well" or a typo such as "crahsed"; None if unreadable."""
    raw = _normal(text)
    if not raw:
        return None
    if raw in RESULT_WORDS:
        return (*RESULT_WORDS[raw], None)
    if set(raw.split()) & _NEGATIONS:
        return None  # "not good" isn't good, and "no set" could be poor or a crash: the hatchery should say
    for token in raw.split():
        if token in RESULT_WORDS and token != "set":
            return (*RESULT_WORDS[token], f"Read {text.strip()!r} as {RESULT_TEXT[RESULT_WORDS[token][0]].lower()}.")
    for candidate in (raw, *raw.split()):
        close = difflib.get_close_matches(candidate, list(RESULT_WORDS), n=1, cutoff=0.75)
        if close:
            word = close[0]
            return (*RESULT_WORDS[word], f"Read {text.strip()!r} as {word!r}, so {RESULT_TEXT[RESULT_WORDS[word][0]].lower()}.")
    return None


_HEADER_UNIT = re.compile(r"(?i)\b(?:cfu|colonies)?\s*(?:/|per)\s*(?:\d+\s*)?(?:ml|l|g)\b")


def with_header_unit(text: str, header: str) -> str:
    """"2400" under "Vibrio CFU/mL" is 2400 CFU/mL: a cell with no unit takes the one its header names."""
    unit = _HEADER_UNIT.search(header)
    if unit is None or lab_rules.read_count(text).unit is not None or lab_rules.read_count(text).value is None:
        return text
    written = unit[0].strip()
    if not written.lower().startswith(("cfu", "col")):
        written = ("CFU " if written.lower().startswith("per") else "CFU") + written
    return f"{text} {written}"


# ---------------------------------------------------------------- reading a file


@dataclass
class Row:
    row: int
    code: str
    tank_text: str
    tank_id: str | None  # None until the import creates it
    spawn_date: date
    end_date: date | None
    result: str
    outcome: str | None
    broodstock: str | None
    stocked: int | None
    set_count: int | None
    crash_day: int | None
    algae: str | None
    note: str | None
    species: str | None
    extra: dict
    labs: list[tuple[str, str]] = field(default_factory=list)  # (test, result as written)
    algae_pct: dict = field(default_factory=dict)  # lipid_pct, protein_pct, carb_pct
    signs: dict = field(default_factory=dict)  # Batch sign fields
    duplicate: bool = False

    def signature(self) -> tuple:
        place = _place_key(self.tank_id) if self.tank_id else tank_key(self.tank_text)
        return (self.code.casefold(), place, self.spawn_date)


@dataclass
class Parsed:
    columns: list[Column]
    rows: list[Row] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    new_tanks: dict[str, str] = field(default_factory=dict)  # place key -> id of the tank to create
    spellings: dict[str, Counter] = field(default_factory=dict)
    rows_read: int = 0
    notes: list[str] = field(default_factory=list)
    source: dict = field(default_factory=dict)
    dates: sheets.DateOrder = field(default_factory=lambda: sheets.DateOrder("mdy", "not_needed"))

    @property
    def new_rows(self) -> list[Row]:
        return [r for r in self.rows if not r.duplicate]

    @property
    def skipped_rows(self) -> int:
        return len({p.row for p in self.problems if p.kind == "skipped"})


def _is_header(cells: list[str]) -> bool:
    """A header names the spawn date and at least one other column a run sheet keeps. A title such as "Spawning log
    2026" names only one, so it isn't taken for the header."""
    kinds = [run_field_for(c) for c in cells if c.strip()]
    return "spawn_date" in kinds and sum(1 for k in kinds if k) >= 2


def parse_sheet(data: bytes, session: Session, *, create_tanks: bool = True, today: date | None = None,
                filename: str | None = None, sheet: str | None = None, date_order: str | None = None) -> Parsed:
    today = today or date.today()
    try:
        table = sheets.read_table(data, filename, sheet)
    except SheetError as error:
        raise RunSheetError(str(error)) from None
    records = sheets.content_rows(table)
    if not records:
        raise RunSheetError("That file has no rows." if table.kind == "csv" else f"The sheet {table.sheet!r} is empty.")
    header = sheets.find_header(records, _is_header)
    if header is None:
        raise RunSheetError("Couldn't find a header row with a Spawn date column. A row near the top should name the columns.")
    body = records[header.body_start:]
    if len(body) > config.RUN_SHEET_MAX_ROWS:
        raise RunSheetError(f"That file has more than {config.RUN_SHEET_MAX_ROWS:,} rows. Split it and import each part.")
    columns = _columns(header.cells, [cells for _, cells in body], table.delimiter)
    by_field = {c.field: c for c in columns if c.field and c.field not in ("extra", *MANY_COLUMNS)}
    for needed in ("tank", "result"):
        if needed not in by_field:
            word = "Tank" if needed == "tank" else "Outcome (or Result)"
            raise RunSheetError(f"Couldn't find a {word} column. Each row needs one.")

    def column_cells(kind: str) -> list[str]:
        column = by_field.get(kind)
        return [cells[column.index] for _, cells in body if column and column.index < len(cells)]

    date_cells = column_cells("spawn_date") + column_cells("end_date")
    try:
        dates = sheets.detect_order(date_cells, date_order)
    except SheetError as error:
        raise RunSheetError(str(error)) from None
    titles = [c for n, cells in records if n in header.before for c in cells]
    year = sheets.season_year([*titles, table.sheet or "", filename or ""]) or sheets.full_date_year(date_cells)

    places = Places(session)
    parsed = Parsed(columns=columns, source=table.view(header), dates=dates, notes=sheets.header_notes(header))

    def cell(row: list[str], kind: str) -> str:
        column = by_field.get(kind)
        text = row[column.index].strip() if column and column.index < len(row) else ""
        return "" if text.lower() in _EMPTY else text

    no_year = ("has no year, and the file doesn't say which season it is. Add the year, or a title such as "
               "'2026 season' above the header.")
    for number, cells in body:
        parsed.rows_read += 1
        kept: list[str] = []  # cells that couldn't be read into their field, kept in the run's note as written

        def problem(message: str, column: str | None, kind: str, number=number) -> None:
            parsed.problems.append(Problem(number, column, message, kind))

        spawn_text = cell(cells, "spawn_date")
        try:
            spawn = sheets.read_date(spawn_text, dates.order, year) if spawn_text else None
        except MissingYear:
            problem(f"{spawn_text!r} {no_year}", FIELD_LABELS["spawn_date"], "skipped")
            continue
        if spawn is None:
            message = f"Couldn't read the spawn date {spawn_text!r}." if spawn_text else "No spawn date."
            problem(message, FIELD_LABELS["spawn_date"], "skipped")
            continue
        if spawn > today:
            problem("The spawn date is in the future.", FIELD_LABELS["spawn_date"], "skipped")
            continue

        result_text = cell(cells, "result")
        read = read_result(result_text) if result_text else None
        if read is None:
            message = f"Couldn't read the outcome {result_text!r}. Use good, poor or crashed." if result_text else "No outcome."
            problem(message, FIELD_LABELS["result"], "skipped")
            continue
        result, outcome, result_note = read
        if result_note:
            problem(result_note, FIELD_LABELS["result"], "note")

        tank_text = cell(cells, "tank")
        if not tank_text:
            problem("No tank.", FIELD_LABELS["tank"], "skipped")
            continue
        tank_id = places.tank(tank_text)
        if tank_id is None:
            if not create_tanks:
                problem(f"No tank called {tank_text!r}. Add it in Setup, or let the import create it.", FIELD_LABELS["tank"], "skipped")
                continue
            # A new tank takes the spelling the sheet uses most: "T-11" over a stray "T11"
            spelling = parsed.spellings.setdefault(tank_key(tank_text), Counter())
            spelling[new_tank_id(tank_text)] += 1
            parsed.new_tanks[tank_key(tank_text)] = spelling.most_common(1)[0][0]

        def keep(kind: str, text: str, message: str, kept=kept) -> None:
            label = FIELD_LABELS.get(kind, kind)
            problem(f"{message}, so it was kept in the note.", label, "left_out")
            kept.append(f"{label}: {text}")

        end_date = None
        end_text = cell(cells, "end_date")
        if end_text:
            try:
                end_date = sheets.read_date(end_text, dates.order, year)
            except MissingYear:
                keep("end_date", end_text, f"{end_text!r} has no year")
            else:
                if end_date is None:
                    keep("end_date", end_text, f"Couldn't read the end date {end_text!r}")
                elif end_date < spawn:
                    keep("end_date", end_text, "The end date is before the spawn date")
                    end_date = None
                elif end_date > today:
                    keep("end_date", end_text, "The end date is in the future")
                    end_date = None

        def number_cell(kind: str, read_cell, cells=cells, kept=kept):
            text = cell(cells, kind)
            if not text:
                return None
            try:
                value = read_cell(text)
            except ValueError:
                keep(kind, text, f"{text!r} isn't a number")
                return None
            if note := value.note(text):
                problem(note, FIELD_LABELS[kind], "note")
                kept.append(f"{FIELD_LABELS[kind]}: {text}")
            return None if value.value is None else int(value.value)

        def count(kind: str):
            column = by_field.get(kind)
            return number_cell(kind, lambda written: read_count(written, column.decimal_comma))

        stocked = count("stocked")
        set_count = count("set_count")
        crash_day = number_cell("crash_day", lambda written: sheets.Number(parse_day(written)))
        said_day = crash_day_in(result_text) if result == "crashed" else None
        if said_day is not None and crash_day is None:
            crash_day = said_day
            problem(f"Crash day {said_day} was read from the outcome {result_text!r}.", FIELD_LABELS["crash_day"], "note")
        elif said_day is not None and said_day != crash_day:
            problem(f"The outcome says day {said_day} and Crash day says {crash_day}; {crash_day} was used.",
                    FIELD_LABELS["crash_day"], "note")
        if end_date is None and crash_day is not None:
            end_date = spawn + timedelta(days=crash_day)

        extra: dict = {}
        for column in columns:
            if column.field != "extra":
                continue
            text = cells[column.index].strip() if column.index < len(cells) else ""
            if text.lower() in _EMPTY:
                continue
            if column.numeric:
                try:
                    value = sheets.read_number(text, decimal_comma=column.decimal_comma)
                except ValueError:
                    problem(f"{text!r} isn't a number, so it was kept in the note.", column.header, "left_out")
                    kept.append(f"{column.header}: {text}")
                    continue
                if value.value is not None:
                    extra[column.extra_key] = value.value
                if note := value.note(text):
                    problem(note, column.header, "note")
                    kept.append(f"{column.header}: {text}")
            else:
                extra[column.extra_key] = text[:200]

        labs: list[tuple[str, str]] = []
        for column in columns:
            if column.field != "bacteria":
                continue
            text = cells[column.index].strip() if column.index < len(cells) else ""
            if text.lower() in _EMPTY:
                continue
            result_text = with_header_unit(text, column.header)
            count = lab_rules.read_count(result_text)
            labs.append((column.header[:80], result_text[:200]))
            if count.flag == "tntc":
                problem(f"{text!r} is too many to count, so it was saved with no number.", column.header, "note")
            elif count.value is None:
                problem(f"{text!r} isn't a count, so it was saved as written with no number.", column.header, "note")
            elif count.bound:
                problem(f"{text!r} is a limit, so the comparison takes it at {count.value:g}.",
                        column.header, "note")

        algae_pct: dict = {}
        for kind, key in PCT_COLUMNS.items():
            column = by_field.get(kind)
            text = cell(cells, kind)
            if not text or column is None:
                continue
            try:
                value = sheets.read_number(text, decimal_comma=column.decimal_comma)
            except ValueError:
                keep(kind, text, f"{text!r} isn't a number")
                continue
            if value.value is None:
                continue
            if not 0 <= value.value <= 100:
                keep(kind, text, f"{text!r} isn't a share between 0 and 100%")
                continue
            if note := value.note(text):
                problem(note, FIELD_LABELS[kind], "note")
                kept.append(f"{FIELD_LABELS[kind]}: {text}")
            algae_pct[key] = value.value
        if sum(algae_pct.values()) > 100:
            keep("algae_lipid", ", ".join(f"{v:g}%" for v in algae_pct.values()), "The algae shares add up to more than 100%")
            algae_pct = {}

        signs: dict = {}
        for kind, seen_key, day_key in (("feeding_stopped", None, "feeding_stopped_day"),
                                        ("stalled", "stalled_development", "stalled_day"),
                                        ("gutballs", "gutballs_seen", "gutballs_day")):
            column = by_field.get(kind)
            # Read as typed: the sheet's blank words include "x", which here means the sign was seen
            text = cells[column.index].strip() if column and column.index < len(cells) else ""
            try:
                seen, day = read_sign(text)
            except ValueError:
                keep(kind, text, f"Couldn't read {text!r} as yes, no or a day")
                continue
            if day is not None and day > config.RUN_MAX_DAY:
                keep(kind, text, f"Day {day} is past any larval run")
                continue
            if seen_key is None:
                # Only the day is kept for feeding; a plain yes or no has no field, so the note keeps it
                if day is None and seen is not None:
                    keep(kind, text, "There's a yes or no but no day")
                    continue
            elif seen is not None:
                signs[seen_key] = seen
            if day is not None:
                signs[day_key] = day

        note = " ".join(filter(None, [cell(cells, "note"), f"As written on the sheet: {'; '.join(kept)}." if kept else ""]))
        code = cell(cells, "code") or f"{tank_text} {spawn.isoformat()}"
        parsed.rows.append(Row(
            row=number, code=code[:40], tank_text=tank_text, tank_id=tank_id, spawn_date=spawn, end_date=end_date,
            result=result, outcome=outcome, broodstock=cell(cells, "broodstock")[:80] or None, stocked=stocked,
            set_count=set_count, crash_day=crash_day, algae=cell(cells, "algae")[:200] or None,
            note=note[:NOTE_MAX_CHARS] or None, species=cell(cells, "species")[:40] or None, extra=extra,
            labs=labs, algae_pct=algae_pct, signs=signs,
        ))

    _mark_duplicates(parsed, session)
    return parsed


def _mark_duplicates(parsed: Parsed, session: Session) -> None:
    """A run already saved (same code, tank and spawn date), or earlier in the same file, is a duplicate."""
    seen = {
        (b.code.casefold(), _place_key(b.tank_id), b.spawn_date) for b in session.exec(select(models.Batch))
    }
    for row in parsed.rows:
        signature = row.signature()
        row.duplicate = signature in seen
        seen.add(signature)
    # A tank only duplicate rows would have used isn't made
    needed = {tank_key(r.tank_text) for r in parsed.new_rows if r.tank_id is None}
    parsed.new_tanks = {k: v for k, v in parsed.new_tanks.items() if k in needed}


# ---------------------------------------------------------------- preview and commit


def _row_view(row: Row, new_tanks: dict[str, str]) -> dict:
    return {
        "row": row.row, "code": row.code, "tank_id": row.tank_id or new_tanks.get(tank_key(row.tank_text), row.tank_text),
        "new_tank": row.tank_id is None, "spawn_date": row.spawn_date.isoformat(),
        "end_date": row.end_date.isoformat() if row.end_date else None, "result": row.result, "outcome": row.outcome,
        "broodstock": row.broodstock, "stocked": row.stocked, "set_count": row.set_count, "crash_day": row.crash_day,
        "algae": row.algae, "extra": row.extra, "labs": [{"test": t, "result": r} for t, r in row.labs],
        "algae_pct": row.algae_pct, "signs": row.signs, "duplicate": row.duplicate,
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
        "tanks_to_create": sorted(parsed.new_tanks.values(), key=str.casefold),
        "problems": [
            {"row": p.row, "column": p.column, "message": p.message, "kind": p.kind} for p in problems[:MAX_PROBLEMS]
        ],
        "more_problems": max(len(problems) - MAX_PROBLEMS, 0),
        "notes": parsed.notes,
    }


def _line_for_new_tanks(session: Session) -> str | None:
    """The seawater line new tanks join: the hatchery's only line. With several, which tank is on which is unknown."""
    lines = session.exec(select(models.Line.id)).all()
    return lines[0] if len(lines) == 1 else None


def _new_tank_line_note(session: Session, parsed: Parsed) -> list[str]:
    # Without a line, an intake log kept per line never reaches these runs in the comparison
    if not parsed.new_tanks:
        return []
    line_id = _line_for_new_tanks(session)
    if line_id is not None:
        line = session.get(models.Line, line_id)
        return [f"New tanks go on the {line.name if line else line_id} seawater line, so its water log counts for their runs."]
    return ["New tanks go on no seawater line. Put each on its line in Setup, or only readings logged for the tank "
            "itself will count for its runs."]


def preview(session: Session, data: bytes, *, create_tanks: bool = True, filename: str | None = None,
            sheet: str | None = None, date_order: str | None = None) -> dict:
    parsed = parse_sheet(data, session, create_tanks=create_tanks, filename=filename, sheet=sheet, date_order=date_order)
    parsed.notes.extend(_new_tank_line_note(session, parsed))
    return _summary(parsed) | {
        "source": parsed.source, **parsed.dates.view(),
        "columns": [
            {"header": c.header, "field": c.field,
             "label": FIELD_LABELS.get(c.field or "") or (c.extra_key if c.field == "extra" else None), "note": c.note}
            for c in parsed.columns
        ],
        "rows": [_row_view(r, parsed.new_tanks) for r in parsed.rows[: config.RUN_SHEET_PREVIEW_ROWS]],
    }


def _room_for_new_tanks(session: Session, created_rooms: list[str]) -> str:
    rooms = sorted(session.exec(select(models.Room)), key=lambda r: r.id)
    larval = next((r for r in rooms if r.kind == "larval"), None)
    if larval is not None:
        return larval.id
    room_id = "larval"
    while session.get(models.Room, room_id) is not None:
        room_id += "-2"
    session.add(models.Room(id=room_id, name="Larval room", kind="larval"))
    created_rooms.append(room_id)
    return room_id


def commit(session: Session, data: bytes, filename: str | None, *, create_tanks: bool = True, sheet: str | None = None,
           date_order: str | None = None) -> dict:
    """Save the rows `preview` showed as ready, as closed runs. Saves nothing when every row is a duplicate."""
    parsed = parse_sheet(data, session, create_tanks=create_tanks, filename=filename, sheet=sheet, date_order=date_order)
    rows = parsed.new_rows
    record = None
    if rows:
        hatchery = session.get(models.Hatchery, 1)
        who = hatchery.user_name if hatchery else None
        record = models.RunImport(
            filename=(filename or "runs.csv")[:200], imported_at=datetime.now().replace(microsecond=0), imported_by=who,
            rows_read=parsed.rows_read, rows_saved=len(rows), rows_skipped=parsed.skipped_rows,
        )
        session.add(record)
        session.flush()
        created_rooms: list[str] = []
        made: dict[str, str] = {}
        if parsed.new_tanks:
            room_id = _room_for_new_tanks(session, created_rooms)
            line_id = _line_for_new_tanks(session)
            for key, tank_id in parsed.new_tanks.items():
                session.add(models.Tank(id=tank_id, room_id=room_id, line_id=line_id, status="empty"))
                made[key] = tank_id
            session.flush()
        for row in rows:
            tank_id = row.tank_id or made[tank_key(row.tank_text)]
            batch = models.Batch(
                code=row.code, tank_id=tank_id, species=row.species or (hatchery.species if hatchery else "pacific_oyster"),
                spawn_date=row.spawn_date, stocked=row.stocked or 0, status="closed", outcome=row.outcome,
                closed_on=row.end_date, note=row.note, broodstock_source=row.broodstock, set_count=row.set_count,
                result=row.result, crash_day=row.crash_day, extra=row.extra or None, import_id=record.id, **row.signs,
            )
            session.add(batch)
            session.flush()
            if row.algae or row.algae_pct:
                session.add(models.AlgaeFeed(batch_id=batch.id, species_or_strain=row.algae or run_records.UNNAMED_ALGAE,
                                             note="From the run sheet", created_by=who, **row.algae_pct))
            for test, result in row.labs:
                lab = models.LabResult(batch_id=batch.id, sampled_on=row.spawn_date, test=test, result=result,
                                       note="From the run sheet, which gives no sample date; dated the spawn date.",
                                       created_by=who)
                run_records.read_lab(lab)
                session.add(lab)
        record.created_tanks = sorted(made.values())
        record.created_rooms = created_rooms or None
        session.add(record)
        session.commit()
    return _summary(parsed) | {"import_id": record.id if record else None, "rows_saved": len(rows)}


def undo_import(session: Session, import_id: int) -> bool:
    """Delete an import's runs, their feeds and lab results, and the tanks and room it made if nothing else uses them."""
    record = session.get(models.RunImport, import_id)
    if record is None:
        return False
    batches = list(session.exec(select(models.Batch).where(models.Batch.import_id == import_id)))
    ids = [b.id for b in batches]
    if ids:
        for table in (models.AlgaeFeed, models.LabResult):
            for row in session.exec(select(table).where(table.batch_id.in_(ids))):
                session.delete(row)
        session.flush()
    for batch in batches:
        session.delete(batch)
    session.flush()
    for tank_id in record.created_tanks or []:
        tank = session.get(models.Tank, tank_id)
        if tank is not None and tank_blocker(session, tank_id) is None:
            session.delete(tank)
    session.flush()
    for room_id in record.created_rooms or []:
        room = session.get(models.Room, room_id)
        if room is not None and not session.exec(select(models.Tank).where(models.Tank.room_id == room_id)).first():
            session.delete(room)
    session.delete(record)
    session.commit()
    return True


def imports_view(session: Session) -> list[dict]:
    now = datetime.now()
    return [
        {
            "id": r.id, "filename": r.filename, "imported_at": r.imported_at.isoformat(), "when_text": fmt_when(r.imported_at, now),
            "imported_by": r.imported_by, "rows_read": r.rows_read, "rows_saved": r.rows_saved, "rows_skipped": r.rows_skipped,
            "created_tanks": r.created_tanks or [],
        }
        for r in session.exec(select(models.RunImport).order_by(models.RunImport.imported_at.desc(), models.RunImport.id.desc()))
    ]
