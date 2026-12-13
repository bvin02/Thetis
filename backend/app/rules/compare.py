"""Compare good and bad larval runs: what the bad runs had in common. Pure functions.

This finds differences, never causes. A season gives a few dozen runs at most, and many factors are compared at once,
so some will differ by chance alone. Every sentence here says "differed" or "bad runs had", and the counts are always
shown so a reader can judge for themselves.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import numpy as np

from app import config

GOOD = "good"
BAD_RESULTS = ("poor", "crashed")
RESULTS = (GOOD, *BAD_RESULTS)

# What each outcome a hatchery records means for the comparison, when it gave no good/poor/crashed call of its own
RESULT_FROM_OUTCOME = {"crashed": "crashed", "discarded": "crashed", "moved_to_setting": "good", "harvested": "good"}

WATER_FACTORS: dict[str, tuple[str, str, str]] = {
    # key: (label, reading, how)
    "water_mean_temp_c": ("Mean temperature °C", "temp_c", "mean"),
    "water_max_temp_c": ("Highest temperature °C", "temp_c", "max"),
    "water_min_ph": ("Lowest pH", "ph", "min"),
    "water_mean_salinity_ppt": ("Mean salinity ppt", "salinity_ppt", "mean"),
    "water_min_omega": ("Lowest Ω aragonite", "omega_arag", "min"),
    "water_mean_do_mgl": ("Mean oxygen mg/L", "do_mgl", "mean"),
}
WATER_DIGITS = {"temp_c": 1, "ph": 2, "salinity_ppt": 1, "omega_arag": 2, "do_mgl": 1}
# The same water factors over the first hours after spawning: "water_mean_temp_c" -> "first_mean_temp_c"
FIRST_FACTORS: dict[str, tuple[str, str]] = {
    "first_" + key.removeprefix("water_"): (key, f"{label}, first {config.COMPARE_FIRST_HOURS} h")
    for key, (label, _, _) in WATER_FACTORS.items()
}

# How factors are grouped on the page, in this order
GROUPS: dict[str, str] = {
    "record": "Run record",
    "water": "Water, whole run",
    "water_first": f"Water, first {config.COMPARE_FIRST_HOURS} h",
    "lab": "Lab results",
    "algae": "Algae quality",
    "signs": "Microscope signs",
}


def result_of(result: str | None, outcome: str | None) -> str | None:
    """The hatchery's own call, or one read from how the run ended."""
    if result in RESULTS:
        return result
    return RESULT_FROM_OUTCOME.get(outcome or "")


# ---------------------------------------------------------------- water during a run


def run_window(spawn_date: date, end_date: date) -> tuple[datetime, datetime]:
    return datetime.combine(spawn_date, time()), datetime.combine(end_date, time(23, 59, 59))


def first_window(spawn_date: date) -> tuple[datetime, datetime]:
    start = datetime.combine(spawn_date, time())
    return start, start + timedelta(hours=config.COMPARE_FIRST_HOURS)


def water_first(readings: Iterable[tuple[datetime, Mapping[str, float | None]]],
                spawn_date: date) -> tuple[dict[str, float], int]:
    """The water factors from readings in the first hours after spawning, under their first_ keys."""
    found, count = water_during(readings, *first_window(spawn_date))
    return {key: found[whole] for key, (whole, _) in FIRST_FACTORS.items() if whole in found}, count


def water_during(readings: Iterable[tuple[datetime, Mapping[str, float | None]]], start: datetime,
                 end: datetime) -> tuple[dict[str, float], int]:
    """The run-level water factors from every reading taken between start and end, and how many readings that was."""
    seen: dict[str, list[float]] = {}
    count = 0
    for at, values in readings:
        if not start <= at <= end:
            continue
        count += 1
        for key, value in values.items():
            if value is not None:
                seen.setdefault(key, []).append(float(value))
    found: dict[str, float] = {}
    for key, (_, reading, how) in WATER_FACTORS.items():
        values = seen.get(reading)
        if not values:
            continue
        value = statistics.fmean(values) if how == "mean" else (max(values) if how == "max" else min(values))
        found[key] = round(value, WATER_DIGITS[reading] + 1)
    return found, count


# ---------------------------------------------------------------- the comparison


@dataclass(frozen=True)
class FactorInfo:
    key: str
    label: str
    kind: str  # number | category
    source: str  # record | run sheet | water log | lab results | algae fed
    digits: int = 1
    group: str = "record"  # a key of GROUPS


@dataclass(frozen=True)
class RunFacts:
    id: int
    code: str
    result: str  # good | poor | crashed
    numbers: Mapping[str, float] = field(default_factory=dict)
    labels: Mapping[str, str] = field(default_factory=dict)


@dataclass
class CategoryRow:
    value: str
    good: int
    bad: int
    share_bad: float  # 0–100


@dataclass
class Factor:
    key: str
    label: str
    kind: str
    source: str
    n_good: int
    n_bad: int
    evidence: str  # clear | some | slight | none | too_little_data | no_variation
    sentence: str
    p_value: float | None = None
    method: str | None = None
    median_good: float | None = None
    median_bad: float | None = None
    difference: float | None = None  # bad minus good
    rows: list[CategoryRow] = field(default_factory=list)


@dataclass
class Comparison:
    n_good: int
    n_poor: int
    n_crashed: int
    enough_runs: bool
    notes: list[str]
    factors: list[Factor]

    @property
    def n_bad(self) -> int:
        return self.n_poor + self.n_crashed


def _midranks(values: np.ndarray) -> np.ndarray:
    """Ranks from 1, ties sharing their average rank."""
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(len(values))
    sorted_values = values[order]
    start = 0
    while start < len(values):
        stop = start
        while stop + 1 < len(values) and sorted_values[stop + 1] == sorted_values[start]:
            stop += 1
        ranks[order[start:stop + 1]] = (start + stop) / 2 + 1
        start = stop + 1
    return ranks


def rank_sum_p(first: Sequence[float], second: Sequence[float]) -> float:
    """Exact two-sided p-value of the Mann-Whitney (Wilcoxon rank-sum) test, ties included.

    Counts, over every way of choosing which runs are in the smaller group, how often its rank sum lands at least as far
    from the expected sum as the observed one. Ranks are doubled so ties stay whole numbers and the counting is exact.
    """
    small, large = (first, second) if len(first) <= len(second) else (second, first)
    n1, n = len(small), len(small) + len(large)
    if n1 == 0 or len(large) == 0:
        return 1.0
    values = np.array([*small, *large], dtype=float)
    doubled = np.rint(_midranks(values) * 2).astype(int)
    if n > config.COMPARE_EXACT_MAX_RUNS:
        return _shuffled_p(values, n1, lambda v, k: float(_midranks(v)[:k].sum()), centre=n1 * (n + 1) / 2)
    total = int(doubled.sum())
    counts = np.zeros((n1 + 1, total + 1))
    counts[0, 0] = 1.0
    for rank in doubled:
        counts[1:, rank:] = counts[1:, rank:] + counts[:-1, : total + 1 - rank]
    observed = int(doubled[:n1].sum())
    centre = n1 * (n + 1)  # doubled expected rank sum
    sums = np.arange(total + 1)
    extreme = np.abs(sums - centre) >= abs(observed - centre)
    return float(min(1.0, counts[n1, extreme].sum() / counts[n1].sum()))


def _shuffled_p(values: np.ndarray, n1: int, statistic, centre: float) -> float:
    rng = np.random.default_rng(config.COMPARE_SEED)
    observed = abs(statistic(values, n1) - centre)
    hits = 0
    for _ in range(config.COMPARE_SHUFFLES):
        if abs(statistic(rng.permutation(values), n1) - centre) >= observed - 1e-9:
            hits += 1
    return (hits + 1) / (config.COMPARE_SHUFFLES + 1)


def _chi_square(bad: np.ndarray, groups: np.ndarray, n_groups: int) -> float:
    totals = np.bincount(groups, minlength=n_groups).astype(float)
    bad_counts = np.bincount(groups, weights=bad, minlength=n_groups)
    share = bad.mean()
    expected_bad = totals * share
    expected_good = totals * (1 - share)
    good_counts = totals - bad_counts
    with np.errstate(divide="ignore", invalid="ignore"):
        parts = np.where(expected_bad > 0, (bad_counts - expected_bad) ** 2 / expected_bad, 0.0)
        parts += np.where(expected_good > 0, (good_counts - expected_good) ** 2 / expected_good, 0.0)
    return float(parts.sum())


def category_p(values: Sequence[str], bad: Sequence[bool]) -> float:
    """Permutation p-value for whether the share of bad runs differs between values: the result labels are shuffled
    a fixed number of times with a fixed seed, so the same data always gives the same answer."""
    names = sorted(set(values))
    groups = np.array([names.index(v) for v in values])
    labels = np.array(bad, dtype=float)
    observed = _chi_square(labels, groups, len(names))
    rng = np.random.default_rng(config.COMPARE_SEED)
    hits = sum(
        _chi_square(rng.permutation(labels), groups, len(names)) >= observed - 1e-9 for _ in range(config.COMPARE_SHUFFLES)
    )
    return (hits + 1) / (config.COMPARE_SHUFFLES + 1)


def evidence_for(p: float) -> str:
    if p < 0.01:
        return "clear"
    if p < 0.05:
        return "some"
    if p < 0.2:
        return "slight"
    return "none"


EVIDENCE_LABEL = {
    "clear": "Clear difference",
    "some": "Some difference",
    "slight": "Slight, could be chance",
    "none": "No clear difference",
    "too_little_data": "Too little data",
    "no_variation": "Same for every run",
}
EVIDENCE_ORDER = ("clear", "some", "slight", "none", "no_variation", "too_little_data")


def fmt_value(value: float, digits: int) -> str:
    if abs(value) >= 10000:
        return f"{value:,.0f}"
    text = f"{value:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _chance(p: float, enough: bool) -> str:
    if not enough:
        return "There are too few runs to say whether that is more than chance."
    if p >= 0.2:
        return f"A gap like this turns up often by chance alone (p = {p:.2f})."
    if p < 0.005:
        return f"A gap this large turns up by chance in fewer than 1 of 100 random splits of these runs (p = {p:.2g})."
    return f"A gap this large turns up by chance in about {round(p * 100)} of 100 random splits of these runs (p = {p:.2g})."


def in_sentence(label: str) -> str:
    """"Avg temp °C" -> "avg temp °C", keeping "pH" and "Ω" as written."""
    return label[:1].lower() + label[1:] if label[1:2].islower() or label[1:2] == " " else label


def _number_factor(info: FactorInfo, good: list[float], bad: list[float], enough: bool) -> Factor:
    base = Factor(key=info.key, label=info.label, kind="number", source=info.source, n_good=len(good), n_bad=len(bad),
                  evidence="too_little_data", sentence="")
    if good:
        base.median_good = statistics.median(good)
    if bad:
        base.median_bad = statistics.median(bad)
    if good and bad:
        base.difference = base.median_bad - base.median_good
    if len(good) < config.COMPARE_MIN_PER_GROUP or len(bad) < config.COMPARE_MIN_PER_GROUP:
        base.sentence = (f"Too little data: {len(good)} good and {len(bad)} bad runs have a value, and at least "
                         f"{config.COMPARE_MIN_PER_GROUP} of each are needed to compare.")
        return base
    if len(set(good) | set(bad)) == 1:
        base.evidence = "no_variation"
        base.sentence = f"Every run had the same {in_sentence(info.label)}: {fmt_value(good[0], info.digits)}."
        return base
    p = rank_sum_p(bad, good)
    base.p_value, base.method = p, "Exact Mann-Whitney test on the two groups' values"
    base.evidence = evidence_for(p)
    mg, mb = fmt_value(base.median_good, info.digits), fmt_value(base.median_bad, info.digits)
    if mg == mb:
        base.sentence = (f"Good and bad runs had the same median {in_sentence(info.label)}, {mg}, though the spread differed. "
                         f"{_chance(p, enough)}")
    else:
        direction = "higher" if base.median_bad > base.median_good else "lower"
        base.sentence = (f"Bad runs had a {direction} median {in_sentence(info.label)} than good runs: {mb} against {mg}. "
                         f"{_chance(p, enough)}")
    return base


def _category_factor(info: FactorInfo, pairs: list[tuple[str, bool]], enough: bool) -> Factor:
    good_n = sum(1 for _, bad in pairs if not bad)
    bad_n = len(pairs) - good_n
    counts: dict[str, list[int]] = {}
    for value, bad in pairs:
        counts.setdefault(value, [0, 0])[1 if bad else 0] += 1
    rows = sorted(
        (CategoryRow(value=v, good=c[0], bad=c[1], share_bad=round(100 * c[1] / (c[0] + c[1]), 1)) for v, c in counts.items()),
        key=lambda r: (-(r.good + r.bad), r.value.casefold()),
    )
    base = Factor(key=info.key, label=info.label, kind="category", source=info.source, n_good=good_n, n_bad=bad_n,
                  evidence="too_little_data", sentence="", rows=rows)
    if good_n < config.COMPARE_MIN_PER_GROUP or bad_n < config.COMPARE_MIN_PER_GROUP:
        base.sentence = (f"Too little data: {good_n} good and {bad_n} bad runs have a value, and at least "
                         f"{config.COMPARE_MIN_PER_GROUP} of each are needed to compare.")
        return base
    if len(rows) == 1:
        base.evidence = "no_variation"
        base.sentence = f"Every run had the same {in_sentence(info.label)}: {rows[0].value}."
        return base
    if len(rows) == len(pairs):
        base.evidence = "too_little_data"
        base.sentence = f"Every run had its own {in_sentence(info.label)}, so there are no groups to compare."
        return base
    p = category_p([v for v, _ in pairs], [b for _, b in pairs])
    base.p_value, base.method = p, f"Permutation test, results shuffled {config.COMPARE_SHUFFLES:,} times"
    base.evidence = evidence_for(p)
    overall = round(100 * bad_n / len(pairs))
    sized = [r for r in rows if r.good + r.bad >= config.COMPARE_MIN_PER_GROUP] or rows
    worst = max(sized, key=lambda r: (r.share_bad, r.good + r.bad))
    n = worst.good + worst.bad
    base.sentence = (f"{worst.bad} of {n} runs with {in_sentence(info.label)} {worst.value} were bad ({round(worst.share_bad)}%), "
                     f"against {overall}% of all runs. {_chance(p, enough)}")
    return base


def compare(runs: Sequence[RunFacts], factors: Sequence[FactorInfo]) -> Comparison:
    """Split runs into good and bad (poor or crashed), and say how each factor differed between them."""
    results = Counter(r.result for r in runs if r.result in RESULTS)
    n_good, n_bad = results[GOOD], results["poor"] + results["crashed"]
    enough = n_good >= config.COMPARE_MIN_RUNS and n_bad >= config.COMPARE_MIN_RUNS
    notes: list[str] = []
    if not enough:
        notes.append(
            f"Only {n_good} good and {n_bad} bad runs. That is too few runs to call any pattern: the numbers are shown, but "
            f"a difference between so few runs is easily chance. At least {config.COMPARE_MIN_RUNS} of each are needed."
        )
    found: list[Factor] = []
    for info in factors:
        if info.kind == "number":
            good = [r.numbers[info.key] for r in runs if r.result == GOOD and info.key in r.numbers]
            bad = [r.numbers[info.key] for r in runs if r.result in BAD_RESULTS and info.key in r.numbers]
            found.append(_number_factor(info, good, bad, enough))
        else:
            pairs = [(r.labels[info.key], r.result in BAD_RESULTS) for r in runs if r.result in RESULTS and info.key in r.labels]
            found.append(_category_factor(info, pairs, enough))
    tested = [f for f in found if f.p_value is not None]
    if len(tested) > 1:
        notes.append(
            f"{len(tested)} factors were compared. With that many, about {max(1, round(len(tested) * 0.05))} could show "
            "p below 0.05 by chance alone, so treat any one difference as a lead to check, not an answer."
        )
    notes.append("These are differences between good and bad runs, not causes. Something that differed may only travel "
                 "with the real cause, such as the time of year.")
    found.sort(key=lambda f: (EVIDENCE_ORDER.index(f.evidence), f.p_value if f.p_value is not None else 2.0, f.label.casefold()))
    return Comparison(n_good=n_good, n_poor=results["poor"], n_crashed=results["crashed"], enough_runs=enough, notes=notes,
                      factors=found)


def spawn_month(spawn_date: date) -> str:
    return spawn_date.strftime("%B")


def is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
