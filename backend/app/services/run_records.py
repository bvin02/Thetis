"""Run records: each larval run's broodstock, algae, water, checks, lab results and outcome, and the good-versus-bad
comparison across them. DB glue around rules/compare.py."""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime

from sqlmodel import Session, select

from app import config, models
from app.rules import compare as rules
from app.rules import lab as lab_rules
from app.rules.text import fmt_day_month


class RunError(ValueError):
    """Something about the request the user can fix. Becomes a 422 with this message."""


def effective_result(batch: models.Batch) -> str | None:
    return rules.result_of(batch.result, batch.outcome)


def _end_date(batch: models.Batch, today: date) -> date | None:
    """When the run ended, as far as the record says. A running batch runs to today."""
    if batch.status == "active":
        return today
    return batch.closed_on


def _water_rows(session: Session) -> tuple[list[models.WaterReading], dict[int, list[models.Check]]]:
    readings = list(session.exec(select(models.WaterReading).order_by(models.WaterReading.measured_at)))
    checks: dict[int, list[models.Check]] = defaultdict(list)
    for check in session.exec(select(models.Check).order_by(models.Check.sampled_at, models.Check.id)):
        checks[check.batch_id].append(check)
    return readings, checks


WATER_VALUES = ("temp_c", "salinity_ppt", "ph", "omega_arag", "do_mgl")


def _readings_for(batch: models.Batch, tank: models.Tank | None, log: list[models.WaterReading],
                  checks: list[models.Check]) -> list[tuple[datetime, dict]]:
    """The water log at the run's tank or on its line, and the readings its own checks recorded."""
    line_id = tank.line_id if tank else None
    found = [
        (r.measured_at, {k: getattr(r, k) for k in WATER_VALUES})
        for r in log if r.tank_id == batch.tank_id or (line_id is not None and r.line_id == line_id)
    ]
    found += [(c.sampled_at, {k: getattr(c, k) for k in WATER_VALUES}) for c in checks]
    return found


def water_for_run(batch: models.Batch, tank: models.Tank | None, log, checks, today: date) -> dict:
    end = _end_date(batch, today)
    if end is None:
        return {"factors": {}, "readings": 0, "window": None, "first": {}, "first_readings": 0,
                "note": "The record has no end date, so the water during this run can't be worked out."}
    start, stop = rules.run_window(batch.spawn_date, end)
    readings = _readings_for(batch, tank, log, checks)
    factors, count = rules.water_during(readings, start, stop)
    first, first_count = rules.water_first(readings, batch.spawn_date)
    note = None if count else "No water readings were logged for this tank or its line during the run."
    return {"factors": factors, "readings": count, "window": [batch.spawn_date.isoformat(), end.isoformat()], "note": note,
            "first": first, "first_readings": first_count}


SIGN_FIELDS = ("feeding_stopped_day", "stalled_development", "stalled_day", "gutballs_seen", "gutballs_day")


def run_view(batch: models.Batch, tank: models.Tank | None, n_checks: int) -> dict:
    result = effective_result(batch)
    return {
        "id": batch.id, "code": batch.code, "tank_id": batch.tank_id, "line_id": tank.line_id if tank else None,
        "species": batch.species, "spawn_date": batch.spawn_date.isoformat(), "spawn_text": fmt_day_month(batch.spawn_date),
        "closed_on": batch.closed_on.isoformat() if batch.closed_on else None,
        "closed_text": fmt_day_month(batch.closed_on) if batch.closed_on else None,
        "status": batch.status, "outcome": batch.outcome, "result": result,
        "result_from": "record" if batch.result in rules.RESULTS else ("outcome" if result else None),
        "broodstock_source": batch.broodstock_source, "stocked": batch.stocked or None, "set_count": batch.set_count,
        "crash_day": batch.crash_day, "extra": batch.extra or {}, "note": batch.note, "n_checks": n_checks,
        "signs": {key: getattr(batch, key) for key in SIGN_FIELDS},
        "imported": batch.import_id is not None, "is_example": batch.is_example,
    }


def list_runs(session: Session) -> list[dict]:
    tanks = {t.id: t for t in session.exec(select(models.Tank))}
    counts: dict[int, int] = defaultdict(int)
    for check in session.exec(select(models.Check)):
        counts[check.batch_id] += 1
    batches = session.exec(select(models.Batch).order_by(models.Batch.spawn_date.desc(), models.Batch.id.desc()))
    return [run_view(b, tanks.get(b.tank_id), counts[b.id]) for b in batches]


def _get(session: Session, run_id: int) -> models.Batch:
    batch = session.get(models.Batch, run_id)
    if batch is None:
        raise KeyError(run_id)
    return batch


def feed_view(feed: models.AlgaeFeed) -> dict:
    return {
        "id": feed.id, "fed_on": feed.fed_on.isoformat() if feed.fed_on else None, "species_or_strain": feed.species_or_strain,
        "culture_batch": feed.culture_batch, "amount": feed.amount, "lipid_pct": feed.lipid_pct,
        "protein_pct": feed.protein_pct, "carb_pct": feed.carb_pct, "note": feed.note, "created_by": feed.created_by,
    }


def lab_reading(lab: models.LabResult) -> tuple[str, lab_rules.Count]:
    """The test's kind and the count read from its result. Rows saved before counts were read are read now."""
    if lab.test_kind is None:
        return lab_rules.kind_of_test(lab.test), lab_rules.read_count(lab.result)
    return lab.test_kind, lab_rules.Count(lab.count, lab.count_unit, lab.count_bound, lab.count_flag)


def read_lab(lab: models.LabResult) -> None:
    """Store what test and result say, keeping result as written."""
    count = lab_rules.read_count(lab.result)
    lab.test_kind = lab_rules.kind_of_test(lab.test)
    lab.count, lab.count_unit, lab.count_bound, lab.count_flag = count.value, count.unit, count.bound, count.flag


def count_text(count: lab_rules.Count) -> str | None:
    """How the result was read, such as "2,400 CFU/mL" or "at most 10"; None when it isn't a count."""
    if count.flag == "tntc":
        return "Too many to count"
    if count.value is None:
        return None
    text = rules.fmt_value(count.value, 2) if count.value < 1000 else f"{count.value:,.0f}"
    text += f" {count.unit}" if count.unit else ""
    return {"<": f"at most {text}", ">": f"more than {text}"}.get(count.bound or "", text)


def lab_view(lab: models.LabResult) -> dict:
    kind, count = lab_reading(lab)
    return {
        "id": lab.id, "sampled_on": lab.sampled_on.isoformat(), "test": lab.test, "result": lab.result, "lab": lab.lab,
        "note": lab.note, "created_by": lab.created_by, "test_kind": kind, "test_kind_label": lab_rules.KIND_LABEL[kind],
        "count": count.value, "count_unit": count.unit, "count_bound": count.bound, "count_flag": count.flag,
        "count_text": count_text(count),
    }


def run_detail(session: Session, run_id: int, today: date | None = None) -> dict:
    today = today or date.today()
    batch = _get(session, run_id)
    tank = session.get(models.Tank, batch.tank_id)
    log, checks_by_batch = _water_rows(session)
    checks = checks_by_batch.get(batch.id, [])
    feeds = session.exec(select(models.AlgaeFeed).where(models.AlgaeFeed.batch_id == batch.id)
                         .order_by(models.AlgaeFeed.fed_on, models.AlgaeFeed.id))
    labs = session.exec(select(models.LabResult).where(models.LabResult.batch_id == batch.id)
                        .order_by(models.LabResult.sampled_on, models.LabResult.id))
    water = water_for_run(batch, tank, log, checks, today)
    water["rows"] = [
        {"key": key, "label": label, "value": water["factors"][key]}
        for key, (label, _, _) in rules.WATER_FACTORS.items() if key in water["factors"]
    ]
    water["first_rows"] = [
        {"key": key, "label": label, "value": water["first"][key]}
        for key, (_, label) in rules.FIRST_FACTORS.items() if key in water["first"]
    ]
    return run_view(batch, tank, len(checks)) | {
        "water": water,
        "checks": [
            {
                "id": c.id, "sampled_at": c.sampled_at.isoformat(), "day": (c.sampled_at.date() - batch.spawn_date).days,
                "pct_dead": c.pct_dead, "pct_abnormal": c.pct_abnormal, "mean_len_um": c.mean_len_um, "gut": c.gut,
                "live_est": c.live_est, "level": c.level,
            }
            for c in checks
        ],
        "algae": [feed_view(f) for f in feeds],
        "labs": [lab_view(lab) for lab in labs],
    }


def _who(session: Session) -> str | None:
    hatchery = session.get(models.Hatchery, 1)
    return hatchery.user_name if hatchery else None


def _clean(text: str | None, limit: int) -> str | None:
    text = (text or "").strip()
    return text[:limit] or None


PCT_FIELDS = ("lipid_pct", "protein_pct", "carb_pct")
PCT_TEXT = {"lipid_pct": "Lipid", "protein_pct": "Protein", "carb_pct": "Carbohydrate"}


def _check_feed(batch: models.Batch, feed: models.AlgaeFeed) -> None:
    feed.species_or_strain = _clean(feed.species_or_strain, 80) or ""
    if not feed.species_or_strain:
        raise RunError("Say which algae was fed.")
    if feed.fed_on is not None and feed.fed_on > date.today():
        raise RunError("Fed on can't be in the future.")
    if feed.fed_on is not None and feed.fed_on < batch.spawn_date:
        raise RunError("Fed on can't be before the spawn date.")
    for key in PCT_FIELDS:
        value = getattr(feed, key)
        if value is not None and not 0 <= value <= 100:
            raise RunError(f"{PCT_TEXT[key]} is a share of dry weight, so it's between 0 and 100%.")
    if sum(getattr(feed, key) or 0 for key in PCT_FIELDS) > 100:
        raise RunError("Lipid, protein and carbohydrate add up to more than 100%.")
    feed.culture_batch, feed.amount, feed.note = _clean(feed.culture_batch, 80), _clean(feed.amount, 40), _clean(feed.note, 500)


def add_feed(session: Session, run_id: int, *, fed_on: date | None, species_or_strain: str, culture_batch: str | None,
             amount: str | None, note: str | None, lipid_pct: float | None = None, protein_pct: float | None = None,
             carb_pct: float | None = None) -> dict:
    batch = _get(session, run_id)
    feed = models.AlgaeFeed(batch_id=batch.id, fed_on=fed_on, species_or_strain=species_or_strain, culture_batch=culture_batch,
                            amount=amount, note=note, lipid_pct=lipid_pct, protein_pct=protein_pct, carb_pct=carb_pct,
                            created_by=_who(session))
    _check_feed(batch, feed)
    session.add(feed)
    session.commit()
    session.refresh(feed)
    return feed_view(feed)


def _row(session: Session, table, run_id: int, row_id: int):
    batch = _get(session, run_id)
    row = session.get(table, row_id)
    if row is None or row.batch_id != batch.id:
        raise KeyError(row_id)
    return batch, row


def update_feed(session: Session, run_id: int, feed_id: int, changes: dict) -> dict:
    """Change the fields given, such as the lipid and protein shares once the algae room's analysis is back."""
    batch, feed = _row(session, models.AlgaeFeed, run_id, feed_id)
    for key, value in changes.items():
        setattr(feed, key, value)
    try:
        _check_feed(batch, feed)
    except RunError:
        session.rollback()
        raise
    session.add(feed)
    session.commit()
    session.refresh(feed)
    return feed_view(feed)


def _check_lab(lab: models.LabResult) -> None:
    lab.test, lab.result = _clean(lab.test, 80) or "", _clean(lab.result, 200) or ""
    if not lab.test or not lab.result:
        raise RunError("A lab result needs the test and its result.")
    if lab.sampled_on > date.today():
        raise RunError("Sampled on can't be in the future.")
    lab.lab, lab.note = _clean(lab.lab, 80), _clean(lab.note, 500)
    read_lab(lab)


def add_lab(session: Session, run_id: int, *, sampled_on: date, test: str, result: str, lab: str | None,
            note: str | None) -> dict:
    batch = _get(session, run_id)
    row = models.LabResult(batch_id=batch.id, sampled_on=sampled_on, test=test, result=result, lab=lab, note=note,
                           created_by=_who(session))
    _check_lab(row)
    session.add(row)
    session.commit()
    session.refresh(row)
    return lab_view(row)


def update_lab(session: Session, run_id: int, lab_id: int, changes: dict) -> dict:
    _, row = _row(session, models.LabResult, run_id, lab_id)
    for key, value in changes.items():
        setattr(row, key, value)
    try:
        _check_lab(row)
    except RunError:
        session.rollback()
        raise
    session.add(row)
    session.commit()
    session.refresh(row)
    return lab_view(row)


_DAY_TEXT = {"crash_day": "Crash day", "feeding_stopped_day": "Stopped feeding", "stalled_day": "Stalled",
             "gutballs_day": "Gutballs"}


def update_run(session: Session, run_id: int, changes: dict) -> dict:
    """Change the run's own call on how it went, its crash day, and the microscope signs staff noted."""
    batch = _get(session, run_id)
    for key, value in changes.items():
        setattr(batch, key, value)
    try:
        if batch.result is not None and batch.result not in rules.RESULTS:
            raise RunError("Result is good, poor or crashed.")
        for key, label in _DAY_TEXT.items():
            day = getattr(batch, key)
            if day is not None and not 0 <= day <= config.RUN_MAX_DAY:
                raise RunError(f"{label} is a day from spawn, between 0 and {config.RUN_MAX_DAY}.")
        # A day means the sign was seen; "not seen" with a day is a contradiction the person should settle
        for seen, day, label in (("stalled_development", "stalled_day", "Stalled"), ("gutballs_seen", "gutballs_day", "Gutballs")):
            if getattr(batch, day) is not None:
                if getattr(batch, seen) is False:
                    raise RunError(f"{label} has a day but says not seen. Clear the day, or say it was seen.")
                setattr(batch, seen, True)
    except RunError:
        session.rollback()
        raise
    session.add(batch)
    session.commit()
    session.refresh(batch)
    tank = session.get(models.Tank, batch.tank_id)
    n_checks = len(session.exec(select(models.Check.id).where(models.Check.batch_id == batch.id)).all())
    return run_view(batch, tank, n_checks)


def delete_row(session: Session, table, run_id: int, row_id: int) -> bool:
    row = session.get(table, row_id)
    if row is None or row.batch_id != run_id:
        return False
    session.delete(row)
    session.commit()
    return True


# ---------------------------------------------------------------- comparison


_SPLIT = re.compile(r"\s*(?:[,;/+&]|\band\b)\s*", re.IGNORECASE)


def algae_mix(names: list[str]) -> str | None:
    """"Iso, Chaet" and "chaet + iso" read the same: "Chaet + Iso"."""
    found: dict[str, str] = {}
    for name in names:
        for part in _SPLIT.split(name):
            part = part.strip()
            if part:
                found.setdefault(part.casefold(), part)
    return " + ".join(found[k] for k in sorted(found)) if found else None


_UNIT_WORDS = {"ph": "pH", "c": "°C", "f": "°F", "mgl": "mg/L", "ppt": "ppt", "pct": "%", "do": "DO", "um": "µm"}


def extra_label(key: str) -> str:
    """"avg_temp_c" -> "Avg temp °C", "min_ph" -> "Min pH": a sheet's own column, readable again."""
    words = [_UNIT_WORDS.get(w, w) for w in key.split("_") if w]
    text = " ".join(words) or key
    return text[:1].upper() + text[1:]


# The algae a run sheet gave composition for but didn't name: a placeholder, never an algae of its own in the mix
UNNAMED_ALGAE = "Not named on the sheet"
ALGAE_FACTORS = {
    "algae_lipid_pct": ("lipid_pct", "Algae lipid %, run mean"),
    "algae_protein_pct": ("protein_pct", "Algae protein %, run mean"),
    "algae_carb_pct": ("carb_pct", "Algae carbohydrate %, run mean"),
}
SIGN_NUMBERS = {
    "sign_feeding_stopped_day": ("feeding_stopped_day", "Day larvae stopped feeding"),
    "sign_stalled_day": ("stalled_day", "Day development stalled"),
    "sign_gutballs_day": ("gutballs_day", "Day gutballs were first seen"),
}
SIGN_CATEGORIES = {
    "sign_stalled": ("stalled_development", "Development stalled"),
    "sign_gutballs": ("gutballs_seen", "Gutballs seen"),
}


def _bacteria(labs: list[models.LabResult]) -> dict[str, list[lab_rules.Count]]:
    found: dict[str, list[lab_rules.Count]] = defaultdict(list)
    for lab in labs:
        kind, count = lab_reading(lab)
        if kind in lab_rules.COMPARED_KINDS and (count.value is not None or count.flag):
            found[kind].append(count)
    return found


def _main_unit(counts: list[lab_rules.Count]) -> str | None:
    units = Counter(c.unit for c in counts if c.unit and c.value is not None)
    return min(units, key=lambda u: (-units[u], u)) if units else None


def _bacteria_factors(built: list[tuple], counts_by_run: dict[int, dict[str, list[lab_rules.Count]]],
                      factors: list[rules.FactorInfo], notes: list[str]) -> None:
    """One factor per kind of test: the highest count in each run, as log10, so a tenfold rise counts the same
    anywhere on the scale. Counts in a unit other than the one most runs used are left out rather than converted."""
    for kind in lab_rules.COMPARED_KINDS:
        every = [c for counts in counts_by_run.values() for c in counts.get(kind, [])]
        if not every:
            continue
        unit = _main_unit(every)
        key, name = f"lab:{kind}", lab_rules.KIND_LABEL[kind]
        limits = too_many = other_unit = 0
        for batch, _, numbers, _ in built:
            counts = counts_by_run.get(batch.id, {}).get(kind, [])
            if any(c.flag == "tntc" for c in counts):
                too_many += 1  # the highest is unknown, and only known to be high
                continue
            usable = [c for c in counts if c.value is not None and c.unit in (None, unit)]
            other_unit += sum(1 for c in counts if c.value is not None and c.unit not in (None, unit))
            if not usable:
                continue
            top = max(usable, key=lambda c: (c.value, c.bound != "<"))
            numbers[key] = round(lab_rules.log_count(top.value), 3)
            limits += top.bound is not None
        label = f"{name}, highest in the run (log10{' ' + unit if unit else ''})"
        factors.append(rules.FactorInfo(key, label, "number", "lab results", 2, "lab"))
        if limits:
            notes.append(f"{name}: on {limits} {'run' if limits == 1 else 'runs'} the highest result was a limit, such as "
                         "\"<10\" or \">300\", and is compared at that limit.")
        if too_many:
            notes.append(f"{name}: {too_many} {'run has' if too_many == 1 else 'runs have'} a result too many to count, so no "
                         f"highest count, and {'it was' if too_many == 1 else 'they were'} left out of this factor.")
        if other_unit:
            notes.append(f"{name}: {other_unit} {'count was' if other_unit == 1 else 'counts were'} in a unit other than "
                         f"{unit}, so left out rather than converted.")


def comparison_inputs(session: Session, today: date | None = None) -> tuple[list[rules.RunFacts], list[rules.FactorInfo], dict]:
    today = today or date.today()
    tanks = {t.id: t for t in session.exec(select(models.Tank))}
    lines = {x.id: x.name for x in session.exec(select(models.Line))}
    log, checks_by_batch = _water_rows(session)
    feeds: dict[int, list[models.AlgaeFeed]] = defaultdict(list)
    for feed in session.exec(select(models.AlgaeFeed)):
        feeds[feed.batch_id].append(feed)
    labs: dict[int, list[models.LabResult]] = defaultdict(list)
    for lab in session.exec(select(models.LabResult)):
        labs[lab.batch_id].append(lab)

    closed = [b for b in session.exec(select(models.Batch).order_by(models.Batch.spawn_date)) if b.status == "closed"]
    # Example runs are made up: once the hatchery has finished runs of its own, they must not sway its comparison
    if any(not b.is_example for b in closed):
        closed = [b for b in closed if not b.is_example]
    built: list[tuple[models.Batch, str, dict[str, float], dict[str, str]]] = []
    extra_kinds: dict[str, set[str]] = defaultdict(set)
    counts_by_run: dict[int, dict[str, list[lab_rules.Count]]] = {}
    no_result = 0
    for batch in closed:
        result = effective_result(batch)
        if result is None:
            no_result += 1
            continue
        tank = tanks.get(batch.tank_id)
        numbers: dict[str, float] = {}
        labels: dict[str, str] = {
            "spawn_month": rules.spawn_month(batch.spawn_date), "tank": batch.tank_id,
        }
        if batch.stocked:
            numbers["stocked"] = float(batch.stocked)
        if batch.broodstock_source:
            labels["broodstock"] = batch.broodstock_source.strip()
        if tank is not None and tank.line_id:
            labels["line"] = lines.get(tank.line_id, tank.line_id)
        run_feeds = feeds.get(batch.id, [])
        mix = algae_mix([f.species_or_strain for f in run_feeds if f.species_or_strain != UNNAMED_ALGAE])
        if mix:
            labels["algae"] = mix
        for key, (column, _) in ALGAE_FACTORS.items():
            shares = [getattr(f, column) for f in run_feeds if getattr(f, column) is not None]
            if shares:
                numbers[key] = round(statistics.fmean(shares), 2)
        for key, (column, _) in SIGN_NUMBERS.items():
            if getattr(batch, column) is not None:
                numbers[key] = float(getattr(batch, column))
        for key, (column, _) in SIGN_CATEGORIES.items():
            day = SIGN_NUMBERS[key + "_day"][0]
            seen = getattr(batch, column)
            seen = True if seen is None and getattr(batch, day) is not None else seen
            if seen is not None:
                labels[key] = "Yes" if seen else "No"
        counts_by_run[batch.id] = _bacteria(labs.get(batch.id, []))
        for key, value in (batch.extra or {}).items():
            if rules.is_number(value):
                numbers[f"extra:{key}"] = float(value)
                extra_kinds[key].add("number")
            elif isinstance(value, str) and value.strip():
                labels[f"extra:{key}"] = value.strip()
                extra_kinds[key].add("text")
        water = water_for_run(batch, tank, log, checks_by_batch.get(batch.id, []), today)
        numbers.update(water["factors"])
        numbers.update(water["first"])
        built.append((batch, result, numbers, labels))

    factors = [
        rules.FactorInfo("stocked", "Larvae stocked", "number", "record", 0),
        rules.FactorInfo("broodstock", "Broodstock source", "category", "record"),
        rules.FactorInfo("algae", "Algae fed", "category", "record"),
        rules.FactorInfo("spawn_month", "Spawn month", "category", "record"),
        rules.FactorInfo("tank", "Tank", "category", "record"),
        rules.FactorInfo("line", "Seawater line", "category", "record"),
    ]
    for key, (label, reading, _) in rules.WATER_FACTORS.items():
        factors.append(rules.FactorInfo(key, label, "number", "water log", rules.WATER_DIGITS[reading], "water"))
    for key in sorted(extra_kinds):
        kind = "number" if extra_kinds[key] == {"number"} else "category"
        if kind == "category":
            # A column with numbers on some runs and words on others is compared by what was written
            for _, _, numbers, labels in built:
                value = numbers.pop(f"extra:{key}", None)
                if value is not None:
                    labels[f"extra:{key}"] = rules.fmt_value(value, 2)
        factors.append(rules.FactorInfo(f"extra:{key}", extra_label(key), kind, "run sheet", 2))

    # The newer records are kept by few hatcheries, so each is listed only once some run has it. Listed, it follows the
    # same rule as every factor: too little data is said, never hidden.
    has_number = {k for _, _, numbers, _ in built for k in numbers}
    has_label = {k for _, _, _, labels in built for k in labels}
    for key, (whole, label) in rules.FIRST_FACTORS.items():
        if key in has_number:
            reading = rules.WATER_FACTORS[whole][1]
            factors.append(rules.FactorInfo(key, label, "number", "water log", rules.WATER_DIGITS[reading], "water_first"))
    notes: list[str] = []
    _bacteria_factors(built, counts_by_run, factors, notes)
    for key, (_, label) in ALGAE_FACTORS.items():
        if key in has_number:
            factors.append(rules.FactorInfo(key, label, "number", "algae fed", 1, "algae"))
    for key, (_, label) in SIGN_CATEGORIES.items():
        if key in has_label:
            factors.append(rules.FactorInfo(key, label, "category", "record", 0, "signs"))
    for key, (_, label) in SIGN_NUMBERS.items():
        if key in has_number:
            factors.append(rules.FactorInfo(key, label, "number", "record", 0, "signs"))

    runs = [rules.RunFacts(id=b.id, code=b.code, result=r, numbers=n, labels=lab) for b, r, n, lab in built]
    info = {"closed_runs": len(closed), "without_result": no_result, "notes": notes}
    return runs, factors, info


def _factor_view(factor: rules.Factor, info: rules.FactorInfo) -> dict:
    digits = info.digits
    fmt = lambda v: rules.fmt_value(v, digits) if v is not None else None  # noqa: E731
    return {
        "key": factor.key, "label": factor.label, "kind": factor.kind, "source": factor.source, "group": info.group,
        "n_good": factor.n_good, "n_bad": factor.n_bad, "evidence": factor.evidence,
        "evidence_label": rules.EVIDENCE_LABEL[factor.evidence], "sentence": factor.sentence,
        "p_value": round(factor.p_value, 4) if factor.p_value is not None else None, "method": factor.method,
        "median_good": factor.median_good, "median_bad": factor.median_bad, "difference": factor.difference,
        "median_good_text": fmt(factor.median_good), "median_bad_text": fmt(factor.median_bad),
        "difference_text": (("+" if factor.difference > 0 else "") + fmt(factor.difference)) if factor.difference is not None else None,
        "rows": [{"value": r.value, "good": r.good, "bad": r.bad, "share_bad": r.share_bad} for r in factor.rows],
    }


def comparison_view(session: Session, today: date | None = None) -> dict:
    runs, factors, info = comparison_inputs(session, today)
    result = rules.compare(runs, factors)
    by_key = {f.key: f for f in factors}
    notes = list(result.notes)
    if info["without_result"]:
        notes.append(f"{info['without_result']} closed runs have no outcome recorded, so they were left out.")
    notes.append("Water factors come from the water log and checks for each run's tank or line, between spawn and end. "
                 "A run that crashed early has fewer days in its averages than one that ran its course.")
    groups = {f.group for f in factors}
    if "water_first" in groups:
        notes.append(f"First {config.COMPARE_FIRST_HOURS} h factors use readings from midnight on the spawn date to "
                     f"{config.COMPARE_FIRST_HOURS} h later, because a record has a spawn date but no time.")
    if "signs" in groups:
        notes.append("Microscope signs are what staff wrote down. A run with nothing written for a sign is left out of that "
                     "factor: a blank means not recorded, not that the sign was absent.")
    notes.extend(info["notes"])
    return {
        "groups": [{"key": key, "label": label} for key, label in rules.GROUPS.items() if key in groups],
        "n_runs": len(runs), "n_good": result.n_good, "n_poor": result.n_poor, "n_crashed": result.n_crashed,
        "n_bad": result.n_bad, "enough_runs": result.enough_runs, "notes": notes,
        "factors": [_factor_view(f, by_key[f.key]) for f in result.factors],
        "min_runs": config.COMPARE_MIN_RUNS, "min_per_group": config.COMPARE_MIN_PER_GROUP,
    }

