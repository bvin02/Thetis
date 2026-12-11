"""Stress the analysis engine on harder synthetic slides and degraded copies of the fixtures.

Synthetic, like the fixtures: the slides come from the same generator (tools/gen_slides.py), so good
numbers here show the engine copes with crowding, clumps and poor photos of *drawn* larvae. They are
not proof of accuracy on real photos.

Groups
  crowd n=…            more larvae per photo (D-stage, 110 µm)
  clumps=…             touching pairs of live larvae
  D-stage, 30% abnormal  the low-pH case
  repo recipes, new seeds  the five fixture recipes with seeds the engine was never checked on
  clean (repo slides)  the six committed slides as they are
  blur, jpeg50_noise, uneven_light, green_cast_dim, phone_eyepiece
                       the six committed slides, degraded

Scoring follows tests/test_analysis.py. In phone_eyepiece (a round, dark-edged field of view) larvae
cut by the rim are left out on both sides: truth keeps larvae drawn entirely inside the lit disc,
and the engine keeps detections that do not touch the edge of the view. That is the same rule as
for a photo's straight edge: a cut larva is flagged and never measured.

Usage (from the repo root)
  uv run --project backend python tools/stress_eval.py data/stress
  uv run --project backend python tools/stress_eval.py data/stress --table data/stress/table.md --only eyepiece
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "tools"))

from app.analysis.engine import analyze  # noqa: E402
from app.analysis.summary import summarize  # noqa: E402
from gen_slides import DEFAULT_SLIDES, make_slide  # noqa: E402

DEGRADATIONS = ("blur", "jpeg50_noise", "uneven_light", "green_cast_dim", "phone_eyepiece")
EYEPIECE_RADIUS_FRAC = 0.42  # of the width: the lit disc is cut off at the top and bottom of a 4:3 photo
EYEPIECE_EDGE_FRAC = 0.05  # soft rim, as a fraction of the radius
# A larva counts as whole when every outline point is inside the rim's half-brightness radius
EYEPIECE_WHOLE_R = 1.0 - EYEPIECE_EDGE_FRAC / 2
GRID_TOLERANCE = 0.01


def degrade(img: np.ndarray, kind: str, rng: np.random.Generator) -> np.ndarray:
    h, w = img.shape[:2]
    f = img.astype(np.float32)
    if kind == "blur":
        return cv2.GaussianBlur(img, (0, 0), 2.0)
    if kind == "jpeg50_noise":
        f += rng.normal(0, 8, f.shape)
        _, buf = cv2.imencode(".jpg", np.clip(f, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 50])
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if kind == "uneven_light":
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        light = 0.55 + 0.45 * (xx / w) * (0.6 + 0.4 * yy / h)
        return np.clip(f * light[..., None], 0, 255).astype(np.uint8)
    if kind == "green_cast_dim":
        f = f * np.array([0.75, 0.95, 0.7]) * 0.8
        return np.clip(f, 0, 255).astype(np.uint8)
    if kind == "phone_eyepiece":
        # A phone held to the eyepiece: round field, dark outside, soft rim, mild blur, JPEG 70
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        r = np.hypot(xx - w / 2, yy - h / 2) / (EYEPIECE_RADIUS_FRAC * w)
        m = np.clip((1.0 - r) / EYEPIECE_EDGE_FRAC, 0, 1)[..., None]
        f = f * m + 15 * (1 - m)
        f = cv2.GaussianBlur(f, (0, 0), 1.2)
        _, buf = cv2.imencode(".jpg", np.clip(f, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 70])
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)
    raise ValueError(kind)


def _inside_eyepiece(item: dict, w: int, h: int) -> bool:
    poly = np.asarray(item["poly"], dtype=np.float64)
    r = np.hypot(poly[:, 0] - w / 2, poly[:, 1] - h / 2) / (EYEPIECE_RADIUS_FRAC * w)
    return bool(r.max() < EYEPIECE_WHOLE_R)


def _contains(det, x: float, y: float) -> bool:
    contour = np.asarray(det.contour, dtype=np.float32).reshape(-1, 1, 2)
    return cv2.pointPolygonTest(contour, (float(x), float(y)), False) >= 0


def evaluate(path: Path, whole_only: bool = False) -> dict:
    """Score one photo against its truth file, as tests/test_analysis.py does.

    whole_only: compare whole larvae only (truth marked "whole", detections not touching the edge).
    """
    image = cv2.imread(str(path))
    meta = json.loads(path.with_suffix(".json").read_text())
    every = meta["truth"]
    truth = [t for t in every if t.get("whole", True)] if whole_only else every

    started = time.perf_counter()
    result = analyze(image)
    ms = (time.perf_counter() - started) * 1000
    dets = [d for d in result.detections if not (whole_only and d.touches_edge)]
    counted = [d for d in dets if d.cls != "ignore"]
    summary = summarize(dets, result.um_per_px)

    hit = {}
    for item in truth:
        for det in dets:
            if _contains(det, item["x"], item["y"]):
                hit[item["id"]] = det
                break

    def score(name: str) -> tuple[int, int, int]:
        wanted = {t["id"] for t in truth if t["cls"] == name}
        tp = sum(1 for i in wanted if i in hit and hit[i].cls == name)
        # A detection on a larva the rim cuts is not a false positive, only an unscored one
        fp = sum(1 for d in counted if d.cls == name
                 and not any(t["cls"] == name and _contains(d, t["x"], t["y"]) for t in every))
        return tp, fp, len(wanted) - tp

    errors = []
    for item in truth:
        det = hit.get(item["id"])
        if item["clump"] is not None or det is None or det.touches_edge or det.clump_n > 1:
            continue
        if det.length_um is None or det.cls == "ignore":
            continue
        errors.append(abs(det.length_um - item["len_um"]))

    total = summary.n_live + summary.n_abnormal + summary.n_dead
    grid_truth = meta["grid"]["spacing_px"] if meta["grid"] else None
    found = result.grid_spacing_px
    if grid_truth is None:
        grid_ok = found is None
    else:
        grid_ok = found is not None and abs(found - grid_truth) / grid_truth <= GRID_TOLERANCE
    return {
        "name": path.stem,
        "truth_n": len(truth),
        "count": total,
        "count_err_pct": 100.0 * (total - len(truth)) / len(truth),
        "dead": score("dead"),
        "abnormal": score("abnormal"),
        "len_abs_errors": errors,
        "grid_ok": grid_ok,
        "grid_spacing_px": found,
        "n_unsure": summary.n_unsure,
        "ms": ms,
    }


def _pr(tp: int, fp: int, fn: int) -> tuple[float, float]:
    return (tp / (tp + fp) if tp + fp else 1.0), (tp / (tp + fn) if tp + fn else 1.0)


def build(out: Path, only: str | None) -> list[tuple[str, Path, bool]]:
    """Render every stress photo under OUT. Returns (group, path, whole_only) in order."""
    slides = out / "slides"
    jobs: list[tuple[str, Path, bool]] = []

    def want(group: str) -> bool:
        return only is None or only in group

    def synth(group: str, name: str, **kw) -> None:
        if want(group):
            make_slide(name, str(slides), **kw)
            jobs.append((group, slides / f"{name}.jpg", False))

    for n in (40, 70, 100, 130):
        for seed in (1, 2, 3):
            synth(f"crowd n={n}", f"crowd-n{n}-s{seed}", seed=seed, n=n, mean_len_um=110, sd_len_um=10,
                  p_dead=0.1, p_abnormal=0.08, stage="d", clumps=0)
    for clumps in (0, 5, 10, 20):
        for seed in (1, 2, 3):
            synth(f"clumps={clumps}", f"clump-c{clumps}-s{seed}", seed=seed, n=70, mean_len_um=150, sd_len_um=15,
                  p_dead=0.08, p_abnormal=0.06, stage="umbo", clumps=clumps)
    for seed in (1, 2, 3, 4, 5):
        synth("D-stage, 30% abnormal", f"abn-d-s{seed}", seed=seed, n=50, mean_len_um=95, sd_len_um=8,
              p_dead=0.1, p_abnormal=0.3, stage="d", clumps=0)
    for off in (100, 200, 300):
        for name, seed, n, mean, sd, pd, pa, gut, stage, grid, clumps in DEFAULT_SLIDES:
            synth("repo recipes, new seeds", f"{name}-seed{seed + off}", seed=seed + off, n=n, mean_len_um=mean,
                  sd_len_um=sd, p_dead=pd, p_abnormal=pa, gut=gut, stage=stage, grid=grid, clumps=clumps)

    fixtures = REPO / "fixtures"
    base = sorted((fixtures / "slides").glob("*.jpg")) + sorted((fixtures / "demo").glob("*.jpg"))
    if want("clean (repo slides)"):
        jobs += [("clean (repo slides)", p, False) for p in base]
    rng = np.random.default_rng(7)
    for kind in DEGRADATIONS:
        for p in base:
            img = cv2.imread(str(p))
            degraded = degrade(img, kind, rng)  # always draw, so each kind's noise does not depend on --only
            if not want(kind):
                continue
            meta = json.loads(p.with_suffix(".json").read_text())
            if kind == "phone_eyepiece":
                h, w = img.shape[:2]
                for item in meta["truth"]:
                    item["whole"] = _inside_eyepiece(item, w, h)
            slides.mkdir(parents=True, exist_ok=True)
            name = f"{p.stem}-{kind}"
            cv2.imwrite(str(slides / f"{name}.jpg"), degraded, [cv2.IMWRITE_JPEG_QUALITY, 95])
            (slides / f"{name}.json").write_text(json.dumps(meta))
            jobs.append((kind, slides / f"{name}.jpg", kind == "phone_eyepiece"))
    return jobs


def table(rows: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    lines = [
        "| group | photos | truth | count err % mean | worst | dead P/R | abnormal P/R | length MAE µm | grid right | unsure |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for g, rs in groups.items():
        errs = [r["count_err_pct"] for r in rs]
        dp, dr = _pr(*np.sum([r["dead"] for r in rs], axis=0))
        ap, ar = _pr(*np.sum([r["abnormal"] for r in rs], axis=0))
        le = [e for r in rs for e in r["len_abs_errors"]]
        mae = f"{np.mean(le):.2f}" if le else "-"
        worst = max(errs, key=abs)
        lines.append(
            f"| {g} | {len(rs)} | {sum(r['truth_n'] for r in rs)} | {np.mean(errs):+.1f} | {worst:+.1f} | "
            f"{dp:.2f}/{dr:.2f} | {ap:.2f}/{ar:.2f} | {mae} | {sum(r['grid_ok'] for r in rs)}/{len(rs)} | "
            f"{sum(r['n_unsure'] for r in rs)} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path, help="folder for the rendered photos (keep it under data/, which git ignores)")
    ap.add_argument("--table", type=Path, help="where to write the markdown table (default OUT/stress.md)")
    ap.add_argument("--only", help="run only the groups whose name contains this text")
    ap.add_argument("--per-photo", action="store_true", help="also list every photo")
    a = ap.parse_args()

    rows = []
    for group, path, whole_only in build(a.out, a.only):
        r = evaluate(path, whole_only=whole_only)
        r["group"] = group
        rows.append(r)
    md = table(rows)
    if a.per_photo:
        md += "\n| photo | truth | count | err % | grid px | length MAE µm |\n|---|---:|---:|---:|---:|---:|\n"
        for r in rows:
            mae = f"{np.mean(r['len_abs_errors']):.2f}" if r["len_abs_errors"] else "-"
            grid = f"{r['grid_spacing_px']:.1f}" if r["grid_spacing_px"] else "-"
            md += f"| {r['name']} | {r['truth_n']} | {r['count']} | {r['count_err_pct']:+.1f} | {grid} | {mae} |\n"
    dest = a.table or a.out / "stress.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(md)
    print(md)
    print(f"Wrote {dest}")


if __name__ == "__main__":
    main()
