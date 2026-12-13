"""Hatchery setup, the data-sharing consent, and the training-label export."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

import cv2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlmodel import Session, select

from app import config, db, models
from app.export_labels import SharingOff, export_labels
from app.main import app
from app.seed import run_seed


@pytest.fixture()
def client():
    run_seed(full=False, reset=True)
    with TestClient(app) as test_client:
        yield test_client


def _add_place(client: TestClient) -> None:
    assert client.post("/api/setup/rooms", json={"id": "c", "name": "Larval room C"}).status_code == 201
    assert client.post("/api/setup/lines", json={"id": "L3", "name": "Line 3"}).status_code == 201
    response = client.post("/api/setup/tanks", json={"id": " t-11 ", "room_id": "C", "line_id": "L3", "volume_l": 1500})
    assert response.status_code == 201, response.text
    assert response.json() == {"id": "T-11", "room_id": "C", "line_id": "L3", "volume_l": 1500, "status": "empty",
                               "on_plan": False}


def _non_synthetic_analysis(client: TestClient, sample: str = "slide-healthy-umbo") -> dict:
    """A sample re-encoded as PNG no longer matches a sample's hash, so it saves as a hatchery's own photo."""
    picture = cv2.imread(str(config.FIXTURES_DIR / "slides" / f"{sample}.jpg"))
    ok, encoded = cv2.imencode(".png", picture)
    assert ok
    analysis = client.post("/api/analyze", files={"file": ("own.png", encoded.tobytes(), "image/png")}).json()
    assert analysis["synthetic"] is False
    return analysis


def _save(client: TestClient, analysis: dict, tank_id: str = "T-03") -> int:
    payload = {
        "tank_id": tank_id,
        "sampled_at": datetime.now().replace(microsecond=0).isoformat(),
        "photos": [{"token": analysis["token"], "detections": analysis["detections"]}],
    }
    response = client.post("/api/checks", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["check_id"]


def _photo_of(check_id: int) -> models.Photo:
    with Session(db.get_engine()) as session:
        return session.exec(select(models.Photo).where(models.Photo.check_id == check_id)).one()


def _export(tmp_path, **options) -> dict:
    with Session(db.get_engine()) as session:
        return export_labels(session, tmp_path, **options)


# ---------------------------------------------------------------- setup


def test_a_new_room_line_and_tank_show_on_the_floor_and_take_a_batch(client):
    _add_place(client)
    setup = client.get("/api/setup").json()
    assert next(r for r in setup["rooms"] if r["id"] == "C")["tank_ids"] == ["T-11"]
    assert next(x for x in setup["lines"] if x["id"] == "L3")["tank_ids"] == ["T-11"]
    tank = next(t for t in setup["tanks"] if t["id"] == "T-11")
    assert tank["on_plan"] is False and tank["delete_blocker"] is None

    floor = client.get("/api/floor").json()
    summary = next(t for t in floor["tanks"] if t["id"] == "T-11")
    assert summary["geom"] is None and summary["level"] == "empty" and summary["line_name"] == "Line 3"
    assert "C" in [room["id"] for room in floor["rooms"]]

    spawned = (date.today() - timedelta(days=4)).isoformat()
    started = client.post("/api/batches", json={"tank_id": "T-11", "code": "PL-1", "spawn_date": spawned, "stocked": 4_000_000})
    assert started.status_code == 201, started.text
    check_id = _save(client, _non_synthetic_analysis(client), tank_id="T-11")
    view = client.get("/api/tanks/T-11").json()
    assert view["batch"]["code"] == "PL-1" and view["latest_check"]["id"] == check_id
    assert client.get("/api/photos/tree").status_code == 200


def test_setup_refuses_bad_and_duplicate_input(client):
    _add_place(client)
    assert client.post("/api/setup/tanks", json={"id": "T-11", "room_id": "C", "volume_l": 10}).status_code == 409
    assert client.post("/api/setup/rooms", json={"id": "A", "name": "Again"}).status_code == 409
    assert client.post("/api/setup/lines", json={"id": "L1", "name": "Again"}).status_code == 409
    for bad in (
        {"id": "T-12", "room_id": "C", "volume_l": 0},
        {"id": "T-12", "room_id": "C", "volume_l": -5},
        {"id": "T 12", "room_id": "C", "volume_l": 10},
        {"id": "", "room_id": "C", "volume_l": 10},
        {"id": "T-12", "room_id": "Z", "volume_l": 10},
        {"id": "T-12", "room_id": "C", "line_id": "L9", "volume_l": 10},
    ):
        assert client.post("/api/setup/tanks", json=bad).status_code == 422, bad
    assert client.post("/api/setup/lines", json={"id": "Main", "name": "Main line"}).status_code == 422
    assert client.post("/api/setup/rooms", json={"id": "D", "name": "  "}).status_code == 422
    assert client.post("/api/setup/rooms", json={"id": "D", "name": "Lab", "kind": "algae"}).status_code == 422
    assert client.put("/api/setup/tanks/T-99", json={"room_id": "C", "volume_l": 10}).status_code == 404


def test_edits(client):
    _add_place(client)
    assert client.put("/api/setup/rooms/C", json={"name": "Setting room 2", "kind": "setting"}).json()["kind"] == "setting"
    assert client.put("/api/setup/lines/L3", json={"name": "North line"}).json()["name"] == "North line"
    moved = client.put("/api/setup/tanks/T-11", json={"room_id": "A", "line_id": None, "volume_l": 900})
    assert moved.status_code == 200 and moved.json()["room_id"] == "A" and moved.json()["line_id"] is None
    summary = next(t for t in client.get("/api/floor").json()["tanks"] if t["id"] == "T-11")
    assert summary["room_name"] == "Larval room A" and summary["line_id"] is None and summary["volume_l"] == 900


def test_delete_only_what_nothing_refers_to(client):
    _add_place(client)
    used = client.delete("/api/setup/tanks/T-01")
    assert used.status_code == 409 and "history" in used.json()["detail"]
    room = client.delete("/api/setup/rooms/C")
    assert room.status_code == 409 and room.json()["detail"] == "T-11 is in this room. Move or delete it first."
    line = client.delete("/api/setup/lines/L3")
    assert line.status_code == 409 and "T-11" in line.json()["detail"]
    setup = client.get("/api/setup").json()
    assert next(t for t in setup["tanks"] if t["id"] == "T-01")["delete_blocker"] == used.json()["detail"]

    assert client.delete("/api/setup/tanks/T-11").status_code == 204
    assert client.delete("/api/setup/rooms/C").status_code == 204
    assert client.delete("/api/setup/lines/L3").status_code == 204
    assert client.delete("/api/setup/tanks/T-11").status_code == 404
    # Line 2's corrosive-water decisions keep it, even with its tanks moved off
    for tank_id in ("T-04", "T-05", "T-06"):
        assert client.put(f"/api/setup/tanks/{tank_id}", json={"room_id": "A", "line_id": "L1", "volume_l": 2000}).status_code == 200
    assert "decisions" in client.delete("/api/setup/lines/L2").json()["detail"]


def test_a_hatchery_set_up_from_nothing():
    db.init_db()
    db.drop_hatchery_tables()
    db.init_db()
    with TestClient(app) as client:
        assert client.get("/api/setup").json()["hatchery"] is None
        assert client.put("/api/setup/consent", json={"on": True}).status_code == 409
        saved = client.put("/api/setup/hatchery", json={"name": "Cove Shellfish", "user_name": "Sam Lee", "user_role": "Manager"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["user_initials"] == "SL" and saved.json()["is_example"] is False
        _add_place(client)
        floor = client.get("/api/floor").json()
        assert floor["seeded"] is True and floor["is_example"] is False
        assert floor["hatchery"]["name"] == "Cove Shellfish" and floor["user"]["name"] == "Sam Lee"
        assert [t["id"] for t in floor["tanks"]] == ["T-11"]


# ---------------------------------------------------------------- consent


def test_consent_is_off_by_default_and_records_on_and_off(client):
    consent = client.get("/api/setup").json()["consent"]
    assert consent["on"] is False and consent["agreed_by"] is None and "never shared with other hatcheries" in consent["text"]

    on = client.put("/api/setup/consent", json={"on": True}).json()
    assert on["on"] is True and on["agreed_by"] == "Dana Ortiz" and on["agreed_version"] == on["text_version"]
    assert on["agreed_at"] is not None and on["withdrawn_at"] is None
    assert client.put("/api/setup/consent", json={"on": True}).json()["agreed_at"] == on["agreed_at"]

    off = client.put("/api/setup/consent", json={"on": False}).json()
    assert off["on"] is False and off["withdrawn_by"] == "Dana Ortiz" and off["withdrawn_at"] is not None
    assert off["agreed_at"] == on["agreed_at"]
    with Session(db.get_engine()) as session:
        assert len(session.exec(select(models.DataConsent)).all()) == 1


def test_each_photo_records_whether_sharing_was_on(client):
    before = _save(client, _non_synthetic_analysis(client))
    client.put("/api/setup/consent", json={"on": True})
    during = _save(client, _non_synthetic_analysis(client, "slide-vibrio-suspect"))
    assert _photo_of(before).consent_id is None
    assert _photo_of(during).consent_id is not None


def test_an_old_database_gets_the_new_column(tmp_path, monkeypatch):
    monkeypatch.setenv("THETIS_DATA_DIR", str(tmp_path))
    with sqlite3.connect(tmp_path / "thetis.db") as connection:
        connection.execute("CREATE TABLE photo (id INTEGER PRIMARY KEY, check_id INTEGER NOT NULL, path VARCHAR NOT NULL)")
        connection.execute("INSERT INTO photo (id, check_id, path) VALUES (1, 1, 'photos/1/1.jpg')")
    db.init_db()
    db.init_db()  # a second start changes nothing
    assert "consent_id" in {c["name"] for c in inspect(db.get_engine()).get_columns("photo")}
    with sqlite3.connect(tmp_path / "thetis.db") as connection:
        assert connection.execute("SELECT consent_id FROM photo WHERE id = 1").fetchone() == (None,)


# ---------------------------------------------------------------- export


def test_export_takes_only_photos_saved_with_consent(client, tmp_path):
    private = _save(client, _non_synthetic_analysis(client))
    with pytest.raises(SharingOff):
        _export(tmp_path)
    client.put("/api/setup/consent", json={"on": True})
    shared = _save(client, _non_synthetic_analysis(client, "slide-vibrio-suspect"))
    synthetic = client.post("/api/samples/slide-d-stage/analyze").json()
    sample = _save(client, synthetic)

    report = _export(tmp_path / "plain")
    shared_id, private_id, sample_id = _photo_of(shared).id, _photo_of(private).id, _photo_of(sample).id
    assert report["images"] == 1
    assert sorted(p.name for p in (tmp_path / "plain" / "labels").iterdir()) == [f"{shared_id}.json"]
    assert not (tmp_path / "plain" / "images" / f"{private_id}.jpg").exists()

    with_samples = _export(tmp_path / "samples", include_synthetic=True)
    assert with_samples["images"] == 2
    assert (tmp_path / "samples" / "images" / f"{sample_id}.jpg").exists()

    client.put("/api/setup/consent", json={"on": False})
    with pytest.raises(SharingOff):
        _export(tmp_path / "after")


def test_export_keeps_corrected_classes_as_corrected(client, tmp_path):
    client.put("/api/setup/consent", json={"on": True})
    analysis = _non_synthetic_analysis(client, "slide-vibrio-suspect")
    dets = analysis["detections"]
    dead = next(d for d in dets if d["cls"] == "dead")
    live = next(d for d in dets if d["cls"] == "live")
    dead.update(cls="live", source="corrected")
    live.update(cls="ignore", source="corrected")
    photo = _photo_of(_save(client, analysis))
    _export(tmp_path)

    coco = json.loads((tmp_path / "labels" / f"{photo.id}.json").read_text())
    assert len(coco["annotations"]) == sum(1 for d in dets if d["cls"] != "ignore")
    corrected = [a for a in coco["annotations"] if a["label_source"] == "corrected"]
    assert len(corrected) == 1
    assert corrected[0]["category_id"] == 1 and corrected[0]["auto_class"] == "dead"
    assert corrected[0]["length_um"] == pytest.approx(dead["length_um"])
    assert all(a["label_source"] == "auto" for a in coco["annotations"] if a is not corrected[0])


def test_export_format_is_valid_coco(client, tmp_path):
    client.put("/api/setup/consent", json={"on": True})
    analysis = _non_synthetic_analysis(client)
    next(d for d in analysis["detections"] if d["cls"] != "ignore").update(source="manual")
    photo = _photo_of(_save(client, analysis))
    _export(tmp_path)

    coco = json.loads((tmp_path / "labels" / f"{photo.id}.json").read_text())
    assert set(coco) == {"info", "categories", "images", "annotations"}
    assert [c["name"] for c in coco["categories"]] == ["live", "abnormal", "dead"]
    (image,) = coco["images"]
    picture = cv2.imread(str(tmp_path / image["file_name"]))
    assert picture is not None and picture.shape[:2] == (image["height"], image["width"])
    assert image["id"] == photo.id and image["um_per_px"] == pytest.approx(photo.um_per_px)
    assert image["consent_version"] == client.get("/api/setup").json()["consent"]["text_version"]

    category_ids = {c["id"] for c in coco["categories"]}
    ids = [a["id"] for a in coco["annotations"]]
    assert ids and len(ids) == len(set(ids))
    for annotation in coco["annotations"]:
        assert annotation["image_id"] == image["id"] and annotation["category_id"] in category_ids
        (polygon,) = annotation["segmentation"]
        assert len(polygon) >= 6 and len(polygon) % 2 == 0
        x, y, w, h = annotation["bbox"]
        assert 0 <= x and 0 <= y and x + w <= image["width"] and y + h <= image["height"]
        assert annotation["area"] > 0 and annotation["iscrowd"] == 0
        assert annotation["label_source"] in ("auto", "corrected", "manual")
        assert annotation["length_um"] is not None
    assert coco["annotations"][0]["label_source"] == "manual" and coco["annotations"][0]["auto_class"] is None
