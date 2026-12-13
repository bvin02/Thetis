"""Which water reading counts: the newest value of each, never filled in from old water chemistry. Pure functions."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from app.rules.series import CheckData

WATER_KEYS = ("temp_c", "salinity_ppt", "ph", "omega_arag", "do_mgl")
RULE_KEYS = ("temp_c", "ph", "omega_arag", "do_mgl")  # the water values a check carries into the rules


@dataclass(frozen=True)
class Reading:
    """Water values taken at one time, by a check or in the water log."""

    at: datetime
    values: Mapping[str, float | None]


def newest_values(readings: Iterable[Reading], keys: Sequence[str],
                  window: timedelta) -> tuple[dict[str, float | None], datetime | None]:
    """The newest value of each key, and when the newest reading was taken. Gaps are filled only from readings within
    `window` of the newest one. Of readings taken at the same time, the one given first wins."""
    values: dict[str, float | None] = dict.fromkeys(keys)
    newest = None
    for reading in sorted(readings, key=lambda r: r.at, reverse=True):
        if newest is not None and newest - reading.at > window:
            break
        for key in keys:
            value = reading.values.get(key)
            if values[key] is None and value is not None:
                values[key] = value
                newest = newest or reading.at
        if all(v is not None for v in values.values()):
            break
    return values, newest


def topped_up(check: CheckData, log: Sequence[Reading], window: timedelta, until: datetime) -> CheckData:
    """The check's water, with each value taken from the water log instead when the log has a newer one, or when the
    check has none and the log has one from no more than `window` before it. `log` is oldest first, and readings after
    `until` are not read, so replaying an old check never sees a later reading."""
    start = bisect_left(log, check.sampled_at - window, key=lambda r: r.at)
    end = bisect_right(log, until, key=lambda r: r.at)
    if start >= end:
        return check
    changes: dict[str, float] = {}
    for key in RULE_KEYS:
        best_at, best = check.sampled_at, getattr(check, key)
        for reading in log[start:end]:
            value = reading.values.get(key)
            # A check's own reading wins a tie with the log; of two log readings at once, the later one saved wins
            if value is not None and (best is None or reading.at > best_at or (reading.at == best_at and key in changes)):
                best_at, best = reading.at, value
                changes[key] = value
    return replace(check, **changes) if changes else check
