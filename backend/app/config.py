"""Configuration: paths, env vars and every threshold or parameter the app uses.

Nothing in here reads or holds ANTHROPIC_API_KEY or THETIS_ACCESS_CODE: only services/claude.py and
services/access.py do.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

FIXTURES_DIR = REPO_ROOT / "fixtures"
SAMPLE_DIRS = (FIXTURES_DIR / "demo", FIXTURES_DIR / "slides")
SEED_FILE = REPO_ROOT / "seed" / "example_hatchery.json"
TOOLS_DIR = REPO_ROOT / "tools"


def data_dir() -> Path:
    """Runtime data folder. THETIS_DATA_DIR overrides the default <repo>/data."""
    configured = os.environ.get("THETIS_DATA_DIR")
    return Path(configured) if configured else REPO_ROOT / "data"


def db_path() -> Path:
    return data_dir() / "thetis.db"


def photos_dir() -> Path:
    return data_dir() / "photos"


def uploads_dir() -> Path:
    return data_dir() / "uploads"


def seed_cache_dir() -> Path:
    """Rendered seed photos. Shared between data folders so tests never re-render them."""
    configured = os.environ.get("THETIS_SEED_CACHE")
    return Path(configured) if configured else REPO_ROOT / "data" / "cache" / "seed-photos"


def frontend_dist() -> Path:
    """The built frontend, which the API serves when it exists. In dev Vite serves the frontend instead."""
    return REPO_ROOT / "frontend" / "dist"


def server_host() -> str:
    """Where `python -m app.serve` listens. THETIS_HOST=0.0.0.0 in a container; localhost otherwise."""
    return os.environ.get("THETIS_HOST", "").strip() or "127.0.0.1"


def server_port() -> int:
    """THETIS_PORT, else PORT (which Render and Railway set), else 8000."""
    return env_int("THETIS_PORT", env_int("PORT", 8000))


# Pilot access gate (services/access.py). The access code itself is not here on purpose.
SESSION_COOKIE = "thetis_session"
SESSION_MAX_AGE_S = 30 * 24 * 3600
SIGN_IN_WINDOW_S = 15 * 60
SIGN_IN_MAX_FAILURES = 5  # wrong codes from one address within the window
SIGN_IN_MAX_FAILURES_ALL = 50  # from every address together, since a forwarded address can be made up
SIGN_IN_CODE_MAX_CHARS = 200

PRESET_NAME_MAX_CHARS = 40
UPLOAD_MAX_AGE_H = 24
UPLOAD_MAX_BYTES = 40 * 1024 * 1024
FUTURE_SAMPLE_TOLERANCE_S = 300  # a clock a few minutes off shouldn't block a save
# A water value outside these can't be a reading. The check form and the water log both refuse it.
WATER_LIMITS: dict[str, tuple[float, float]] = {
    "temp_c": (-5.0, 60.0),
    "salinity_ppt": (0.0, 60.0),
    "ph": (0.0, 14.0),
    "omega_arag": (0.0, 20.0),
    "do_mgl": (0.0, 40.0),
    "alkalinity_umol_kg": (0.0, 10000.0),
}
WATER_LOG_MAX_BYTES = 5 * 1024 * 1024
WATER_LOG_MAX_ROWS = 20000
WATER_LOG_PREVIEW_ROWS = 20
WATER_LOG_AM_TIME = (8, 0)  # when a reading from a "Temp AM" column is saved, as (hour, minute)
WATER_LOG_PM_TIME = (16, 0)
# Reading spreadsheets for both imports (services/sheets.py)
SHEET_HEADER_SEARCH_ROWS = 20  # title and note rows the header can sit under
SHEET_SNIFF_LINES = 50
SHEET_MAX_COLUMNS = 500
SHEET_XLSX_MAX_UNPACKED_BYTES = 60 * 1024 * 1024  # a small .xlsx can unpack into a huge one
SHEET_SERIAL_MIN = 20000  # a bare number in a date column is read as Excel's day count only in this range (1954 to 2119)
SHEET_SERIAL_MAX = 80000
# Numbers loggers and data archives write for "no reading" (BCO-DMO, NCEI and ERDDAP files use -999 or -9999). No
# water reading or count is ever one of these, so a cell holding exactly one is left empty.
SHEET_MISSING_CODES = (-999.0, -9999.0, -99999.0)
# Past-season run sheets and the good-versus-bad comparison (rules/compare.py)
RUN_SHEET_MAX_BYTES = 2 * 1024 * 1024
RUN_SHEET_MAX_ROWS = 5000
RUN_SHEET_PREVIEW_ROWS = 20
COMPARE_MIN_RUNS = 5  # fewer good or bad runs than this: too few to call any pattern
COMPARE_MIN_PER_GROUP = 3  # a factor needs a value on this many runs in each group to be compared
COMPARE_EXACT_MAX_RUNS = 300  # the exact test's counting grows with the square of the runs; past this, shuffle instead
COMPARE_SHUFFLES = 10000
COMPARE_SEED = 20261211  # fixed, so the same runs always give the same p-values
# Conditions in the first day after spawning explain much of later survival, so the water then is compared on its own.
# A record has a spawn date but no time, so the window starts at midnight.
COMPARE_FIRST_HOURS = 24
RUN_MAX_DAY = 120  # a crash or sign day past this is a typo: no larval run lasts that long
ENGINE_VERSION = "cv-0.1"
RULES_VERSION = "rules-0.1"


@dataclass(frozen=True)
class EngineParams:
    """Every number in the image analysis pipeline (SPEC §5)."""

    max_long_side: int = 1600
    gray_r: float = 0.25
    gray_g: float = 0.45
    gray_b: float = 0.30
    # Background estimate
    bg_downsample: int = 4
    bg_kernel_frac: float = 0.2
    bg_sigma_div: float = 6.0
    # Threshold
    mad_to_sigma: float = 1.4826
    thresh_sigma: float = 4.0
    otsu_floor_sigma: float = 3.0
    otsu_frac: float = 0.5
    # Mask cleanup
    close_iters: int = 2
    open_iters: int = 1
    min_component_px: int = 40
    # Open-rim repair
    rim_min_area_px: int = 300
    rim_hull_frac_of_median: float = 0.3
    rim_max_fill_ratio: float = 0.5
    rim_hull_max_frac_of_median: float = 3.0  # a far bigger hull is a scratch or a grid corner, not a shell
    # Features
    contour_epsilon_px: float = 0.6
    contour_max_points: int = 48
    feret_edge_correction_px: float = 3.0
    opened_kernel_frac: float = 0.14
    opened_keep_frac: float = 0.5
    hollow_inner_frac: float = 0.35
    hollow_ring_frac: float = 0.2
    gut_core_frac: float = 0.25
    gut_gain: float = 0.94
    # Classification
    ref_min_area_px: int = 300
    ref_min_solidity: float = 0.9
    ref_max_aspect: float = 1.6
    ref_min_frac_of_largest: float = 0.25  # small round debris must not drag the size reference down
    ignore_min_area_px: int = 60
    ignore_max_aspect: float = 2.6
    bubble_sigma: float = 3.0
    bubble_bright_ratio: float = 1.12  # brighter than the image's typical gray by this factor
    bubble_bright_frac: float = 0.03  # a dark-ringed air bubble has a bright core; tissue never does
    ignore_min_len_um: float = 45.0
    ignore_max_len_um: float = 420.0
    ignore_small_ref_frac: float = 0.35
    ignore_big_ref_frac: float = 4.0
    ignore_big_min_solidity: float = 0.93
    clump_ref_frac: float = 1.35
    clump_max_solidity: float = 0.93
    clump_min_defect: float = 0.12
    debris_max_solidity: float = 0.90  # rougher than any malformed shell, and not a clump
    dead_max_hollowness: float = 0.6
    abnormal_max_solidity: float = 0.955
    unsure_hollow_lo: float = 0.45
    unsure_hollow_hi: float = 0.8
    unsure_solidity_lo: float = 0.945
    unsure_solidity_hi: float = 0.965
    # Grid (Sedgewick-Rafter, 1 mm squares)
    grid_square_um: float = 1000.0
    grid_border_skip_px: int = 4
    grid_peak_mad: float = 8.0
    grid_peak_sigma: float = 4.0
    grid_group_gap_px: int = 2
    grid_max_line_px: int = 15
    grid_min_lines: int = 2
    grid_max_spacing_cv: float = 0.05
    grid_min_spacing_px: float = 100.0
    grid_axis_agree: float = 0.05
    grid_band_pad_px: int = 3
    grid_min_view_frac: float = 0.3  # in a round view, look for lines only where the chord is this share of the widest
    grid_shading_window_px: int = 61  # in a round view, a line must stand out from the profile's median over this window
    # Field of view: a phone photo through the eyepiece is a lit disc in a dark surround
    view_smooth_px: float = 2.0  # blur on the ×bg_downsample copy, so larvae and debris don't break up the surround
    view_lit_percentile: float = 95.0  # the lit level; most of the photo is lit even in a small round view
    view_dark_frac: float = 0.35  # darker than this share of the lit level is outside the view
    view_min_dark_frac: float = 0.002  # a dark region reaching the photo's edge must be this share of it to count
    view_beyond_hull_frac: float = 0.5  # and this share of it must lie beyond the lit field's convex outline
    view_margin_frac: float = 0.015  # of the long side: the soft rim, left out of the analysis
    view_touch_px: int = 3  # an object this close to the rim is cut by it
    # Photo volume
    chamber_depth_mm: float = 1.0
    # Summary
    hist_lo_um: int = 40
    hist_hi_um: int = 420
    hist_bin_um: int = 10
    edge_count_weight: float = 0.5


DEFAULT_ENGINE = EngineParams()


# Shell-length stage bands for Pacific oyster (SPEC §6), in micrometres.
STAGE_BANDS_UM = (
    ("D-stage", 0.0, 120.0),
    ("Early umbo", 120.0, 180.0),
    ("Late umbo", 180.0, 260.0),
    ("Eyed", 260.0, float("inf")),
)


# Hatchery settings and rule thresholds (SPEC §6, §7). A hatchery's `settings` JSON overrides
# the first group. Signal rows are (watch, risk, critical); None means "that rung does not exist".
DEFAULTS: dict = {
    "bucket_l": 20.0,
    "concentration": 50.0,
    "chamber_depth_mm": DEFAULT_ENGINE.chamber_depth_mm,
    "grid_square_um": DEFAULT_ENGINE.grid_square_um,  # side of one counting-grid square: 1,000 µm on a Sedgewick-Rafter
    "expected_growth_um_day": 9.0,
    "target_temp_c": 25.0,
    "check_interval_h": 48,
    "microscope_presets": {},
    # Series
    "baseline_min_days": 0.5,
    "growth_skip_baseline_um": 260.0,
    "spawn_hour": 12,
    # Signals
    "dead_pct": (10.0, 15.0, 20.0),
    "dead_rise_points": 8.0,
    "abnormal_pct": (12.0, 20.0, 30.0),
    "abnormal_rise_points": 8.0,
    "growth_ratio": (0.50, 0.35, 0.20),
    "gut_index": (0.35, 0.25, None),
    "spread_cv": (0.18, 0.26, None),
    "spread_rise": 0.06,
    "loss_per_day": (0.10, 0.15, None),
    "omega_arag": (2.0, 1.5, None),
    "ph": (7.8, 7.65, None),
    "temp_off_c": (2.0, 3.5, None),
    "do_mgl": (6.0, 5.0, None),
    # Line alerts and actions
    "line_alert_min_tanks": 2,
    "line_alert_window_days": 3,
    "line_reading_window_h": 24,  # readings older than this don't fill gaps in a line's or a tank's latest water values
    "discard_dead_pct": 40.0,
    # Save-time estimate warning
    "overstock_warning_ratio": 1.1,
    # What this plant uses. Doses and steps name these. A hatchery's `settings` JSON overrides them.
    "plant": {"buffer": "sodium_carbonate", "disinfectant": "sodium_hypochlorite"},
    # Buffer doses haven't been tried on real water: no amounts until a hatchery has reviewed them and turns this on
    "show_doses": False,
    # The image rules can't tell a pathogen from photos. Until a hatchery has checked the pattern against its own lab
    # results and turns this on, it is described by what was seen and no pathogen-specific step is offered.
    "show_pathogen_patterns": False,
    # Advisor: buffering
    "buffer_target_omega": 3.0,
    "assumed_alkalinity_umol_kg_at_35": 2300.0,  # used only when one of pH and Ω is missing
    "default_salinity_ppt": 30.0,
    # Readings outside these aren't seawater a dose can be worked out for (a typo, or a salinity of 0): no dose, no guess
    "dose_valid_salinity_ppt": (5.0, 45.0),
    "dose_valid_temp_c": (0.0, 40.0),
    "dose_valid_ph": (6.5, 9.5),
    "dose_valid_omega": (0.05, 15.0),
    # Water-log alkalinity outside this is a typo or another unit (mg/L as CaCO3 is about 50 times smaller)
    "plausible_alkalinity_umol_kg": (500.0, 5000.0),
    # Advisor: yield. Guidance figures are from FAO Fisheries Technical Paper 471 (Helm & Bourne, 2004).
    "eyed_um": 260.0,
    "density_limit_per_l": 20000.0,  # §5.1.3: top of the 15,000 to 20,000 per L range for oyster D-larvae
    "density_range_low_per_l": 15000.0,
    "setting_density_per_l": 5000.0,  # §5.4.3: top of the 2,000 to 5,000 per L range at settlement
    "grade_mesh_um": 240,  # §5.4.3: retains the largest larvae, ready to settle
    "feed_cells_per_larva_day": ((100, 2800), (200, 41900), (280, 73100)),  # Table 13, C. gigas, by shell length in µm
    "cull_quantile": 0.15,
    "pace_min_checks": 3,  # a batch needs this many checks before it can set the pace for others
    "slow_pace_ratio": 1.5,  # losing this many times as fast as the pace batch is worth raising
    "project_max_days": 21,  # beyond this a batch isn't on course to reach the eyed stage
    "forecast_min_gain": 50000,  # a smaller gap isn't worth showing against a rough forecast
}


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


# Claude budget guard (SPEC §8). The API key is not here on purpose.
CLAUDE_DEFAULT_MODEL = "claude-sonnet-5-5"
CLAUDE_DAILY_LIMIT_DEFAULT = 100
CLAUDE_MAX_OBJECTS = 12
CLAUDE_CROP_PADDING = 0.30
CLAUDE_CROP_MAX_PX = 256
CLAUDE_CROP_JPEG_QUALITY = 85
CLAUDE_OPINION_MAX_TOKENS = 1500
CLAUDE_EXPLAIN_MAX_TOKENS = 400
CLAUDE_ANALYSIS_MAX_TOKENS = 8000  # includes thinking
CLAUDE_ASK_MAX_TOKENS = 3000  # includes thinking
CLAUDE_ASK_MAX_TURNS = 20
CLAUDE_ASK_MAX_CHARS = 2000
CLAUDE_STREAM_TIMEOUT_S = 300.0
CLAUDE_STREAM_UPDATE_S = 0.12  # how often a running analysis updates the page
CLAUDE_MAX_INSIGHTS = 3
CLAUDE_MAX_PRIORITIES = 3
# How far a reading Claude cites may be from the record: enough for rounding as the app shows it, and no more
CLAUDE_EVIDENCE_TOLERANCE = {
    "pct_dead": 0.6, "pct_abnormal": 0.6, "survival_pct": 0.6, "length_um": 0.6, "cv": 0.006, "gut": 0.006, "growth_um_day": 0.06,
    "loss_pct_per_day": 0.06, "ph": 0.006, "omega_arag": 0.06, "temp_c": 0.06, "do_mgl": 0.06,
}
CLAUDE_EVIDENCE_COUNT_TOLERANCE = 0.01  # counts are often written roundly: 16.5M for 16,482,000
# Models that always think spend part of max_tokens on thinking. This keeps the visible answer whole.
CLAUDE_THINKING_HEADROOM_TOKENS = 1500
CLAUDE_TIMEOUT_S = 60.0
CLAUDE_MAX_RETRIES = 1
# Outline colours on crops, BGR (the same colours as the UI's larva outlines)
CLAUDE_OUTLINE_BGR = {
    "live": (87, 139, 46),
    "abnormal": (14, 98, 194),
    "dead": (43, 54, 194),
    "ignore": (192, 185, 174),
}
