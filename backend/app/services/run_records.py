"""Run records: each larval run's broodstock, algae, water, checks, lab results and outcome, and the good-versus-bad
comparison across them. DB glue around rules/compare.py."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime

from sqlmodel import Session, select

from app import config, models
from app.rules import compare as rules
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
        return {"factors": {}, "readings": 0, "window": None,
                "note": "The record has no end date, so the water during this run can't be worked out."}
    start, stop = rules.run_window(batch.spawn_date, end)
    factors, count = rules.water_during(_readings_for(batch, tank, log, checks), start, stop)
    note = None if count else "No water readings were logged for this tank or its line during the run."
    return {"factors": factors, "readings": count, "window": [batch.spawn_date.isoformat(), end.isoformat()], "note": note}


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
        "culture_batch": feed.culture_batch, "amount": feed.amount, "note": feed.note, "created_by": feed.created_by,
    }


def lab_view(lab: models.LabResult) -> dict:
    return {
        "id": lab.id, "sampled_on": lab.sampled_on.isoformat(), "test": lab.test, "result": lab.result, "lab": lab.lab,
        "note": lab.note, "created_by": lab.created_by,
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


def add_feed(session: Session, run_id: int, *, fed_on: date | None, species_or_strain: str, culture_batch: str | None,
             amount: str | None, note: str | None) -> dict:
    batch = _get(session, run_id)
    name = _clean(species_or_strain, 80)
    if name is None:
        raise RunError("Say which algae was fed.")
    if fed_on is not None and fed_on > date.today():
        raise RunError("Fed on can't be in the future.")
    if fed_on is not None and fed_on < batch.spawn_date:
        raise RunError("Fed on can't be before the spawn date.")
    feed = models.AlgaeFeed(batch_id=batch.id, fed_on=fed_on, species_or_strain=name, culture_batch=_clean(culture_batch, 80),
                            amount=_clean(amount, 40), note=_clean(note, 500), created_by=_who(session))
    session.add(feed)
    session.commit()
    session.refresh(feed)
    return feed_view(feed)


def add_lab(session: Session, run_id: int, *, sampled_on: date, test: str, result: str, lab: str | None,
            note: str | None) -> dict:
    batch = _get(session, run_id)
    test_name, result_text = _clean(test, 80), _clean(result, 200)
    if test_name is None or result_text is None:
        raise RunError("A lab result needs the test and its result.")
    if sampled_on > date.today():
        raise RunError("Sampled on can't be in the future.")
    row = models.LabResult(batch_id=batch.id, sampled_on=sampled_on, test=test_name, result=result_text,
                           lab=_clean(lab, 80), note=_clean(note, 500), created_by=_who(session))
    session.add(row)
    session.commit()
    session.refresh(row)
    return lab_view(row)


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


def comparison_inputs(session: Session, today: date | None = None) -> tuple[list[rules.RunFacts], list[rules.FactorInfo], dict]:
    today = today or date.today()
    tanks = {t.id: t for t in session.exec(select(models.Tank))}
    lines = {x.id: x.name for x in session.exec(select(models.Line))}
    log, checks_by_batch = _water_rows(session)
    feeds: dict[int, list[str]] = defaultdict(list)
    for feed in session.exec(select(models.AlgaeFeed)):
        feeds[feed.batch_id].append(feed.species_or_strain)

    closed = [b for b in session.exec(select(models.Batch).order_by(models.Batch.spawn_date)) if b.status == "closed"]
    # Example runs are made up: once the hatchery has finished runs of its own, they must not sway its comparison
    if any(not b.is_example for b in closed):
        closed = [b for b in closed if not b.is_example]
    built: list[tuple[models.Batch, str, dict[str, float], dict[str, str]]] = []
    extra_kinds: dict[str, set[str]] = defaultdict(set)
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
        mix = algae_mix(feeds.get(batch.id, []))
        if mix:
            labels["algae"] = mix
        for key, value in (batch.extra or {}).items():
            if rules.is_number(value):
                numbers[f"extra:{key}"] = float(value)
                extra_kinds[key].add("number")
            elif isinstance(value, str) and value.strip():
                labels[f"extra:{key}"] = value.strip()
                extra_kinds[key].add("text")
        water = water_for_run(batch, tank, log, checks_by_batch.get(batch.id, []), today)
        numbers.update(water["factors"])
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
        factors.append(rules.FactorInfo(key, label, "number", "water log", rules.WATER_DIGITS[reading]))
    for key in sorted(extra_kinds):
        kind = "number" if extra_kinds[key] == {"number"} else "category"
        if kind == "category":
            # A column with numbers on some runs and words on others is compared by what was written
            for _, _, numbers, labels in built:
                value = numbers.pop(f"extra:{key}", None)
                if value is not None:
                    labels[f"extra:{key}"] = rules.fmt_value(value, 2)
        factors.append(rules.FactorInfo(f"extra:{key}", extra_label(key), kind, "run sheet", 2))
    runs = [rules.RunFacts(id=b.id, code=b.code, result=r, numbers=n, labels=lab) for b, r, n, lab in built]
    info = {"closed_runs": len(closed), "without_result": no_result}
    return runs, factors, info


def _factor_view(factor: rules.Factor, info: rules.FactorInfo) -> dict:
    digits = info.digits
    fmt = lambda v: rules.fmt_value(v, digits) if v is not None else None  # noqa: E731
    return {
        "key": factor.key, "label": factor.label, "kind": factor.kind, "source": factor.source,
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
    return {
        "n_runs": len(runs), "n_good": result.n_good, "n_poor": result.n_poor, "n_crashed": result.n_crashed,
        "n_bad": result.n_bad, "enough_runs": result.enough_runs, "notes": notes,
        "factors": [_factor_view(f, by_key[f.key]) for f in result.factors],
        "min_runs": config.COMPARE_MIN_RUNS, "min_per_group": config.COMPARE_MIN_PER_GROUP,
    }

