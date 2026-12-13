"""Reading a bacterial count out of a lab result as the lab wrote it, and which kind of test it was. Pure functions.

Labs write counts many ways: "2.4e3 CFU/mL", "2,400 cfu/ml", "2.4 x 10^3", "<10", ">300 colonies", "TNTC". The written
result is always kept; this only adds a number where one can be read without guessing, and says when it is a limit
("<10" is at most 10) or was too many to count.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

KIND_LABEL = {
    "vibrio": "Vibrio count",
    "tcbs": "TCBS plate count",
    "total": "Total marine bacteria",
    "other": "Other count",
}
# Kinds compared across runs. "other" is a mix of tests, so its numbers aren't comparable with each other.
COMPARED_KINDS = ("vibrio", "tcbs", "total")


def kind_of_test(test: str) -> str:
    """vibrio | tcbs | total | other, from the test's name. TCBS is a Vibrio plate, but a hatchery that names the plate
    may also run a Vibrio test another way, so the two are kept apart."""
    text = test.lower()
    words = set(re.findall(r"[a-z]+", text))
    if "tcbs" in words:
        return "tcbs"
    if words & {"vibrio", "vibrios", "vibrionaceae"} or re.search(r"\bv\.\s*[a-z]", text):
        return "vibrio"
    if words & {"bacteria", "bacterial", "heterotrophic", "heterotrophs", "tpc", "hpc", "tbc"} or \
            any(phrase in text for phrase in ("plate count", "total count", "marine agar")):
        return "total"
    return "other"


@dataclass(frozen=True)
class Count:
    value: float | None  # None when no number could be read
    unit: str | None = None  # CFU/mL, CFU/g, colonies, or None when the result gave none
    bound: str | None = None  # "<" or ">" when the lab gave a limit, not a count
    flag: str | None = None  # "tntc": too numerous to count


_TNTC = re.compile(r"(?i)^\s*(tntc|too\s+(many|numerous)(\s+to\s+count)?|confluent|overgrown)\b")
_NUMBER = r"\d+(?:[.,]\d+)*(?:\.\d+)?"
_COUNT = re.compile(
    r"(?i)^\s*(?P<bound><=?|>=?|≤|≥|less than|more than|under|over|above|below)?\s*~?\s*"
    rf"(?P<number>{_NUMBER})\s*"
    r"(?:(?:e(?P<exp>[-+]?\d+))|(?:\s*[x×*]\s*10\s*(?:\^|\*\*)?\s*(?P<pow>[-+]?\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹]+)))?"
    r"\s*(?P<unit>.*?)\s*$"
)
_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


def _unit(text: str) -> tuple[str | None, float] | None:
    """The unit a count was written in and what to multiply by for one per mL; None for words that aren't a unit."""
    raw = re.sub(r"\s+", " ", text.lower().replace("·", " ").replace("⁻¹", "-1")).strip(" .")
    if not raw:
        return None, 1.0
    if raw in ("colonies", "colony", "col", "cols", "colonies/plate", "per plate", "/plate", "cfu/plate"):
        return "colonies", 1.0
    match = re.fullmatch(r"(?:cfu|colonies|col)?\s*(?:/|per|in| )\s*(\d+)?\s*(ml|l|g)\b(?:\s*-1)?|cfu|cfus", raw)
    if not match:
        match = re.fullmatch(r"cfu\s*(ml|g)\s*-1", raw)
        if not match:
            return None
        return ("CFU/mL", 1.0) if match[1] == "ml" else ("CFU/g", 1.0)
    if raw in ("cfu", "cfus"):
        return "CFU", 1.0
    per = float(match[1]) if match[1] else 1.0
    if match[2] == "g":
        return "CFU/g", 1.0 / per
    if match[2] == "l":
        return "CFU/mL", 1.0 / (per * 1000)
    return "CFU/mL", 1.0 / per


def _number(text: str) -> float:
    # Counts are whole, so "2,400" is two thousand four hundred; "2,4" is a decimal comma
    if re.fullmatch(r"\d{1,3}(,\d{3})+", text):
        return float(text.replace(",", ""))
    if re.fullmatch(r"\d+,\d+", text):
        return float(text.replace(",", "."))
    return float(text.replace(",", ""))


def read_count(result: str) -> Count:
    """The count in a lab result. A result that isn't a count, such as "low" or "negative", gives value None."""
    text = (result or "").strip()
    if _TNTC.match(text):
        return Count(None, flag="tntc")
    match = _COUNT.match(text)
    if not match:
        return Count(None)
    unit = _unit(match["unit"])
    if unit is None:
        return Count(None)
    try:
        value = _number(match["number"])
    except ValueError:
        return Count(None)
    power = match["exp"] or (match["pow"].translate(_SUPERSCRIPT) if match["pow"] else None)
    if power is not None:
        value *= 10 ** int(power)
    value *= unit[1]
    if not math.isfinite(value) or value < 0:
        return Count(None)
    word = (match["bound"] or "").lower()
    bound = "<" if word[:1] in ("<", "≤") or word in ("less than", "under", "below") else (
        ">" if word else None)
    return Count(value=value, unit=unit[0], bound=bound)


def log_count(value: float) -> float:
    """log10 of a count. A count of zero is taken as 1 so it has a log, which keeps it the lowest value."""
    return math.log10(max(value, 1.0))
