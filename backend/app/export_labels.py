"""Export labelled photos for training the larva-detection model, only those the hatchery agreed to share.

  python -m app.export_labels --out <dir>                       photos saved while data sharing was on
  python -m app.export_labels --out <dir> --include-synthetic   also the synthetic sample photos

Nothing is exported while data sharing is off. Example rows are never exported. Each photo becomes
images/<photo id>.jpg and labels/<photo id>.json, a COCO-style file with that one image: a polygon per larva from its
outline, class live, abnormal or dead ("not a larva" is left out), and where each label came from.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

from sqlmodel import Session, select

from app import config, db, models
from app.services import consent

CATEGORIES = [
    {"id": 1, "name": "live", "supercategory": "larva"},
    {"id": 2, "name": "abnormal", "supercategory": "larva"},
    {"id": 3, "name": "dead", "supercategory": "larva"},
]
CATEGORY_ID = {c["name"]: c["id"] for c in CATEGORIES}


class SharingOff(RuntimeError):
    """Data sharing is off, so nothing may be exported."""


def _area(points: list[list[float]]) -> float:
    """Shoelace area of a closed polygon."""
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1], strict=True):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2


def _annotation(number: int, photo_id: int, det: models.Detection) -> dict | None:
    points = [[float(x), float(y)] for x, y in det.contour or []]
    if det.larva_cls not in CATEGORY_ID or len(points) < 3:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return {
        "id": number,
        "image_id": photo_id,
        "category_id": CATEGORY_ID[det.larva_cls],
        "segmentation": [[value for point in points for value in point]],
        "area": round(_area(points), 2),
        "bbox": [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)],
        "iscrowd": 0,
        "label_source": det.source,  # auto | corrected | manual
        "auto_class": None if det.source == "manual" else det.auto_cls,
        "length_um": det.length_um,
        "length_px": det.length_px,
        "unsure": det.unsure,
        "clump_n": det.clump_n,
        "touches_edge": det.touches_edge,
    }


def coco_for_photo(photo: models.Photo, dets: list[models.Detection], agreement: models.DataConsent) -> dict:
    image = {
        "id": photo.id,
        "file_name": f"images/{photo.id}.jpg",
        "width": photo.width,
        "height": photo.height,
        "um_per_px": photo.um_per_px,
        "calibration": photo.calibration,
        "engine_version": photo.engine_version,
        "synthetic": photo.synthetic,
        "consent_version": agreement.text_version,
    }
    annotations = []
    for det in sorted(dets, key=lambda d: d.number):
        annotation = _annotation(len(annotations) + 1, photo.id, det)
        if annotation is not None:
            annotations.append(annotation)
    return {
        "info": {"description": "Thetis larva labels", "date_created": datetime.now().isoformat(timespec="seconds")},
        "categories": CATEGORIES,
        "images": [image],
        "annotations": annotations,
    }


def export_labels(session: Session, out: Path, include_synthetic: bool = False) -> dict:
    """Write the shared photos and their labels under `out`. Returns a small report."""
    if consent.current(session) is None:
        raise SharingOff("Data sharing is off, so nothing was exported. Turn it on in Setup first.")
    statement = (
        select(models.Photo, models.DataConsent)
        .join(models.DataConsent, models.Photo.consent_id == models.DataConsent.id)
        .join(models.Check, models.Photo.check_id == models.Check.id)
        .where(models.Check.is_example == False)  # noqa: E712
        .order_by(models.Photo.id)
    )
    if not include_synthetic:
        statement = statement.where(models.Photo.synthetic == False)  # noqa: E712
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "labels").mkdir(parents=True, exist_ok=True)
    n_images = n_labels = 0
    for photo, agreement in session.exec(statement):
        dets = list(session.exec(select(models.Detection).where(models.Detection.photo_id == photo.id)))
        coco = coco_for_photo(photo, dets, agreement)
        shutil.copyfile(config.data_dir() / photo.path, out / "images" / f"{photo.id}.jpg")
        (out / "labels" / f"{photo.id}.json").write_text(json.dumps(coco, indent=1), encoding="utf-8")
        n_images += 1
        n_labels += len(coco["annotations"])
    return {"images": n_images, "labels": n_labels}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="folder to write images/ and labels/ into")
    parser.add_argument("--include-synthetic", action="store_true", help="also export synthetic sample photos")
    args = parser.parse_args()
    db.init_db()
    with Session(db.get_engine()) as session:
        try:
            report = export_labels(session, args.out, include_synthetic=args.include_synthetic)
        except SharingOff as error:
            sys.exit(str(error))
    print(f"Exported {report['images']} photos with {report['labels']} labels to {args.out}.")


if __name__ == "__main__":
    main()
