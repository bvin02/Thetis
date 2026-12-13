"""Photos taken through the eyepiece: a round lit field in a dark surround (SPEC §5.2, §5.4)."""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from app.analysis.engine import _outside_view, _to_gray, analyze
from app.config import DEFAULT_ENGINE, FIXTURES_DIR

SLIDES = FIXTURES_DIR / "slides"
RADIUS_FRAC = 0.42  # of the width, so the disc is cut off at the top and bottom of a 4:3 photo
RIM_FRAC = 0.05  # soft rim, as a share of the radius


def _eyepiece(img: np.ndarray) -> np.ndarray:
    """A phone held to the eyepiece: round field, dark outside, soft rim, mild blur, JPEG 70."""
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.hypot(xx - w / 2, yy - h / 2) / (RADIUS_FRAC * w)
    lit = np.clip((1.0 - r) / RIM_FRAC, 0, 1)[..., None]
    f = img.astype(np.float32) * lit + 15 * (1 - lit)
    f = cv2.GaussianBlur(f, (0, 0), 1.2)
    _, buf = cv2.imencode(".jpg", np.clip(f, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 70])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def _load(name: str):
    img = cv2.imread(str(SLIDES / f"{name}.jpg"))
    return _eyepiece(img), json.loads((SLIDES / f"{name}.json").read_text())


def _r(x, y, w: int, h: int):
    """Distance from the centre of the view, in radii."""
    return np.hypot(np.asarray(x) - w / 2, np.asarray(y) - h / 2) / (RADIUS_FRAC * w)


def _contains(det, x: float, y: float) -> bool:
    contour = np.asarray(det.contour, dtype=np.float32).reshape(-1, 1, 2)
    return cv2.pointPolygonTest(contour, (float(x), float(y)), False) >= 0


def test_dark_surround_is_not_a_grid():
    # slide-low-omega has no grid; the surround's edges once read as two lines 1,191 px apart
    img, _ = _load("slide-low-omega")
    result = analyze(img)
    assert result.grid_spacing_px is None
    assert result.calibration == "none"


@pytest.mark.parametrize("name", ["slide-healthy-umbo", "slide-vibrio-suspect"])
def test_grid_inside_a_round_view_is_still_found(name):
    img, truth = _load(name)
    result = analyze(img)
    assert result.grid_spacing_px == pytest.approx(truth["grid"]["spacing_px"], rel=0.01)


def test_larvae_cut_by_the_rim_are_flagged_like_edge_larvae():
    img, truth = _load("slide-eyed")
    h, w = img.shape[:2]
    result = analyze(img)
    counted = [d for d in result.detections if d.cls != "ignore"]

    # The surround once counted as two clumps of five larvae
    assert all(d.clump_n <= 2 for d in counted)
    for det in counted:
        outline = np.asarray(det.contour)
        if _r(outline[:, 0], outline[:, 1], w, h).max() > 1 - RIM_FRAC / 2:
            assert det.touches_edge, f"detection at ({det.cx}, {det.cy}) reaches the rim"

    def outline_r(item) -> float:
        poly = np.asarray(item["poly"])
        return float(_r(poly[:, 0], poly[:, 1], w, h).max())

    well_inside = [t for t in truth["truth"] if outline_r(t) < 1 - 2 * RIM_FRAC]
    assert well_inside
    for item in well_inside:
        hits = [d for d in counted if _contains(d, item["x"], item["y"])]
        assert hits and not hits[0].touches_edge, f"whole larva {item['id']} lost or flagged"
    whole = [t for t in truth["truth"] if outline_r(t) < 1 - RIM_FRAC]
    assert abs(sum(d.clump_n for d in counted if not d.touches_edge) - len(whole)) <= 1


def test_photos_without_a_surround_have_none():
    paths = sorted(SLIDES.glob("*.jpg")) + sorted((FIXTURES_DIR / "demo").glob("*.jpg"))
    for path in paths:
        img = cv2.imread(str(path))
        h, w = img.shape[:2]
        light = 0.55 + 0.45 * np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
        uneven = np.clip(img * light, 0, 255).astype(np.uint8)
        for photo in (img, uneven):
            assert _outside_view(_to_gray(photo, DEFAULT_ENGINE), DEFAULT_ENGINE) is None, path.name


def test_dark_bubble_on_the_edge_is_not_a_surround():
    img = cv2.imread(str(SLIDES / "slide-healthy-umbo.jpg"))
    h, w = img.shape[:2]
    # A thick dark ring cut by the bottom edge, about 5% of the photo, like an air bubble
    cv2.circle(img, (w // 3, h - 20), 170, (25, 30, 30), thickness=110)
    assert _outside_view(_to_gray(img, DEFAULT_ENGINE), DEFAULT_ENGINE) is None
