"""Signals hatchery staff named for crashes: bacterial counts, algae quality, microscope signs and the first day's water,
as records and as factors in the good-versus-bad comparison."""
from __future__ import annotations

import pytest

from app.rules.lab import kind_of_test, log_count, read_count

# ---------------------------------------------------------------- reading a count


@pytest.mark.parametrize(("text", "value", "unit", "bound", "flag"), [
    ("2.4e3 CFU/mL", 2400, "CFU/mL", None, None),
    ("2,400 cfu/ml", 2400, "CFU/mL", None, None),
    ("2.4 x 10^3 CFU/mL", 2400, "CFU/mL", None, None),
    ("2.4×10³ cfu/ml", 2400, "CFU/mL", None, None),
    ("1.2E+04 CFU/100 mL", 120, "CFU/mL", None, None),  # per 100 mL, read per mL
    ("3 cfu ml-1", 3, "CFU/mL", None, None),
    ("50 CFU/g", 50, "CFU/g", None, None),
    ("<10", 10, None, "<", None),
    ("< 10 CFU/mL", 10, "CFU/mL", "<", None),
    (">300 colonies", 300, "colonies", ">", None),
    ("120", 120, None, None, None),
    ("TNTC", None, None, None, "tntc"),
    ("too numerous to count", None, None, None, "tntc"),
    ("low", None, None, None, None),
    ("negative", None, None, None, None),
    ("3 days", None, None, None, None),
])
def test_counts_as_labs_write_them(text, value, unit, bound, flag):
    count = read_count(text)
    assert (count.value, count.unit, count.bound, count.flag) == (value, unit, bound, flag)


@pytest.mark.parametrize(("test", "kind"), [
    ("Vibrio", "vibrio"), ("Vibrio spp. count", "vibrio"), ("V. coralliilyticus qPCR", "vibrio"),
    ("TCBS plate count", "tcbs"), ("Vibrio (TCBS)", "tcbs"), ("Total marine bacteria", "total"),
    ("Marine agar plate", "total"), ("HPC", "total"), ("Ammonia", "other"), ("Dermo", "other"),
])
def test_test_kinds(test, kind):
    assert kind_of_test(test) == kind


def test_log_of_a_zero_count_is_kept_lowest():
    assert log_count(0) == 0 and log_count(1000) == pytest.approx(3)
