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
from app.rules.text import fmt_when
from app.services import sheets
from app.services.setup import tank_blocker
from app.services.sheets import EMPTY as _EMPTY
from app.services.water_log import _NAME_WORDS, Places, Problem, _place_key, _tokens, extra_key, parse_date, parse_number

FIELD_LABELS = {
    "code": "Run", "tank": "Tank", "spawn_date": "Spawn date", "end_date": "End date", "broodstock": "Broodstock",
    "stocked": "Stocked", "set_count": "Set or eyed", "result": "Outcome", "crash_day": "Crash day", "algae": "Algae fed",
    "note": "Note", "species": "Species",
}
MAX_PROBLEMS = 200
HEADER_SEARCH_ROWS = 10

# Words a sheet uses for how a run went: (result, outcome). The outcome is set only when the word says how it ended.
RESULT_WORDS: dict[str, tuple[str, str | None]] = {
    "good": ("good", None), "ok": ("good", None), "okay": ("good", None), "fine": ("good", None), "great": ("good", None),
    "normal": ("good", None), "set well": ("good", "moved_to_setting"), "set": ("good", "moved_to_setting"),
    "moved to setting": ("good", "moved_to_setting"), "to setting": ("good", "moved_to_setting"),
    "eyed": ("good", "moved_to_setting"), "harvested": ("good", "harvested"),
    "poor": ("poor", None), "slow": ("poor", None), "weak": ("poor", None), "low set": ("poor", None),
    "bad": ("poor", None), "poor set": ("poor", None),
    "crash": ("crashed", "crashed"), "crashed": ("crashed", "crashed"), "died": ("crashed", "crashed"),
    "die off": ("crashed", "crashed"), "dieoff": ("crashed", "crashed"), "lost": ("crashed", "crashed"),
    "failed": ("crashed", None), "fail": ("crashed", None),
    "dumped": ("crashed", "discarded"), "dump": ("crashed", "discarded"), "discarded": ("crashed", "discarded"),
    "discard": ("crashed", "discarded"), "tossed": ("crashed", "discarded"),
}
RESULT_TEXT = {"good": "Good", "poor": "Poor", "crashed": "Crashed"}


class RunSheetError(ValueError):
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
    if words & {"spawn", "spawned", "spawning"} or tokens in (["start"], ["start", "date"], ["started"], ["date", "started"]):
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


def _mostly_numbers(cells: list[str]) -> bool:
    filled = [c for c in cells if c.strip().lower() not in _EMPTY]
    numbers = 0
    for cell in filled:
        try:
            parse_number(cell)
            numbers += 1
        except ValueError:
            pass
    return bool(filled) and numbers * 2 > len(filled)


def _columns(headers: list[str], body: list[list[str]]) -> list[Column]:
    columns: list[Column] = []
    taken: set[str] = set()
    keys: set[str] = set()
    for index, header in enumerate(headers):
        name = header.strip()
        cells = [row[index] for row in body if index < len(row)]
        kind = run_field_for(name)
        column = Column(index=index, header=name, field=kind)
        if not name:
            column.field, column.note = None, "No header, so it was ignored."
        elif kind in taken:
            column.field, column.note = None, f"A second {FIELD_LABELS[kind]} column, so it was ignored."
        elif kind == "algae" and _mostly_numbers(cells):
            kind = column.field = None  # an amount of feed, not what was fed: kept as a number below
        if column.field is None and name and column.note is None:
            key = extra_key(name)
            while key in keys:
                key += "_2"
            keys.add(key)
            column.field, column.extra_key, column.numeric = "extra", key, _mostly_numbers(cells)
            column.note = f"Kept as {key}{' (numbers)' if column.numeric else ' (text)'}."
        if column.field and column.field != "extra":
            taken.add(column.field)
        columns.append(column)
    return columns


# ---------------------------------------------------------------- cells


def parse_count(text: str) -> int | None:
    """1200000, 1,200,000, 1.2M, 850k, 1.2e6. None for an empty cell; ValueError otherwise."""
    raw = text.strip().lower().replace(" ", "")
    if raw in _EMPTY:
        return None
    if re.fullmatch(r"\d{1,3}(,\d{3})+", raw):
        raw = raw.replace(",", "")
    scale = 1.0
    if raw[-1:] in ("k", "m"):
        scale, raw = (1e3 if raw[-1] == "k" else 1e6), raw[:-1]
    value = float(raw) * scale
    if value < 0 or value != value or value == float("inf"):
        raise ValueError(text)
    return int(round(value))


def parse_day(text: str) -> int | None:
    """"9", "day 9", "d9", "9 days"."""
    raw = text.strip().lower()
    if raw in _EMPTY:
        return None
    match = re.fullmatch(r"(?:day|d)?\s*(\d{1,3})(?:\s*days?)?", raw)
    if not match:
        raise ValueError(text)
    return int(match[1])


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", text.lower().replace("-", " "))).strip()


def read_result(text: str) -> tuple[str, str | None, str | None] | None:
    """(result, outcome, note) for a word like "crashed d9", "set well" or a typo such as "crahsed"; None if unreadable."""
    raw = _normal(text)
    if not raw:
        return None
    if raw in RESULT_WORDS:
        return (*RESULT_WORDS[raw], None)
    for token in raw.split():
        if token in RESULT_WORDS and token != "set":
            return (*RESULT_WORDS[token], f"Read {text.strip()!r} as {RESULT_TEXT[RESULT_WORDS[token][0]].lower()}.")
    for candidate in (raw, *raw.split()):
        close = difflib.get_close_matches(candidate, list(RESULT_WORDS), n=1, cutoff=0.75)
        if close:
            word = close[0]
            return (*RESULT_WORDS[word], f"Read {text.strip()!r} as {word!r}, so {RESULT_TEXT[RESULT_WORDS[word][0]].lower()}.")
    return None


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

    @property
    def new_rows(self) -> list[Row]:
        return [r for r in self.rows if not r.duplicate]

    @property
    def skipped_rows(self) -> int:
        return len({p.row for p in self.problems if p.kind == "skipped"})


def parse_sheet(data: bytes, session: Session, *, create_tanks: bool = True, today: date | None = None) -> Parsed:
    today = today or date.today()
    try:
        records = sheets.content_rows(sheets.read_table(data))
    except sheets.SheetError as error:
        raise RunSheetError(str(error)) from None
    if not records:
        raise RunSheetError("That file has no rows.")
    header_at = next(
        (i for i, (_, cells) in enumerate(records[:HEADER_SEARCH_ROWS]) if any(run_field_for(c) == "spawn_date" for c in cells)),
        None,
    )
    if header_at is None:
        raise RunSheetError("Couldn't find a header row with a Spawn date column. The first row should name the columns.")
    body = records[header_at + 1:]
    if len(body) > config.RUN_SHEET_MAX_ROWS:
        raise RunSheetError(f"That file has more than {config.RUN_SHEET_MAX_ROWS:,} rows. Split it and import each part.")
    columns = _columns(records[header_at][1], [cells for _, cells in body])
    by_field = {c.field: c for c in columns if c.field and c.field != "extra"}
    for needed in ("tank", "result"):
        if needed not in by_field:
            word = "Tank" if needed == "tank" else "Outcome (or Result)"
            raise RunSheetError(f"Couldn't find a {word} column. Each row needs one.")

    places = Places(session)
    parsed = Parsed(columns=columns)

    def cell(row: list[str], kind: str) -> str:
        column = by_field.get(kind)
        text = row[column.index].strip() if column and column.index < len(row) else ""
        return "" if text.lower() in _EMPTY else text

    for number, cells in body:
        parsed.rows_read += 1

        def problem(message: str, column: str | None, kind: str, number=number) -> None:
            parsed.problems.append(Problem(number, column, message, kind))

        spawn_text = cell(cells, "spawn_date")
        spawn = parse_date(spawn_text) if spawn_text else None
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

        end_date = None
        end_text = cell(cells, "end_date")
        if end_text:
            end_date = parse_date(end_text)
            if end_date is None:
                problem(f"Couldn't read the end date {end_text!r}, so it was left out.", FIELD_LABELS["end_date"], "left_out")
            elif end_date < spawn:
                problem("The end date is before the spawn date, so it was left out.", FIELD_LABELS["end_date"], "left_out")
                end_date = None
            elif end_date > today:
                problem("The end date is in the future, so it was left out.", FIELD_LABELS["end_date"], "left_out")
                end_date = None

        def number_cell(kind: str, read_cell, cells=cells):
            text = cell(cells, kind)
            if not text:
                return None
            try:
                return read_cell(text)
            except ValueError:
                problem(f"{text!r} isn't a number, so it was left out.", FIELD_LABELS[kind], "left_out")
                return None

        stocked = number_cell("stocked", parse_count)
        set_count = number_cell("set_count", parse_count)
        crash_day = number_cell("crash_day", parse_day)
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
                    value = parse_number(text)
                except ValueError:
                    problem(f"{text!r} isn't a number, so it was left out.", column.header, "left_out")
                    continue
                if value is not None:
                    extra[column.extra_key] = value
            else:
                extra[column.extra_key] = text[:200]

        code = cell(cells, "code") or f"{tank_text} {spawn.isoformat()}"
        parsed.rows.append(Row(
            row=number, code=code[:40], tank_text=tank_text, tank_id=tank_id, spawn_date=spawn, end_date=end_date,
            result=result, outcome=outcome, broodstock=cell(cells, "broodstock")[:80] or None, stocked=stocked,
            set_count=set_count, crash_day=crash_day, algae=cell(cells, "algae")[:200] or None,
            note=cell(cells, "note")[:500] or None, species=cell(cells, "species")[:40] or None, extra=extra,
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
        "algae": row.algae, "extra": row.extra, "duplicate": row.duplicate,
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
    }


def preview(session: Session, data: bytes, *, create_tanks: bool = True) -> dict:
    parsed = parse_sheet(data, session, create_tanks=create_tanks)
    return _summary(parsed) | {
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


def commit(session: Session, data: bytes, filename: str | None, *, create_tanks: bool = True) -> dict:
    """Save the rows `preview` showed as ready, as closed runs. Saves nothing when every row is a duplicate."""
    parsed = parse_sheet(data, session, create_tanks=create_tanks)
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
            for key, tank_id in parsed.new_tanks.items():
                session.add(models.Tank(id=tank_id, room_id=room_id, status="empty"))
                made[key] = tank_id
            session.flush()
        for row in rows:
            tank_id = row.tank_id or made[tank_key(row.tank_text)]
            batch = models.Batch(
                code=row.code, tank_id=tank_id, species=row.species or (hatchery.species if hatchery else "pacific_oyster"),
                spawn_date=row.spawn_date, stocked=row.stocked or 0, status="closed", outcome=row.outcome,
                closed_on=row.end_date, note=row.note, broodstock_source=row.broodstock, set_count=row.set_count,
                result=row.result, crash_day=row.crash_day, extra=row.extra or None, import_id=record.id,
            )
            session.add(batch)
            session.flush()
            if row.algae:
                session.add(models.AlgaeFeed(batch_id=batch.id, species_or_strain=row.algae, note="From the run sheet",
                                             created_by=who))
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
