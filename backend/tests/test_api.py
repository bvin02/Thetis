"""The API on a demo-seeded temp database (SPEC §13)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, db, models
from app.main import app
from app.seed import run_seed

DEMO_PHOTO = config.FIXTURES_DIR / "demo" / "t03-today.jpg"
FAKE_KEY = "sk-ant-test-this-must-never-appear"


@pytest.fixture()
def client():
    run_seed(full=False, reset=True)
    with TestClient(app) as test_client:
        yield test_client


def _analyze(client: TestClient) -> dict:
    with DEMO_PHOTO.open("rb") as handle:
        response = client.post("/api/analyze", files={"file": ("t03-today.jpg", handle, "image/jpeg")})
    assert response.status_code == 200, response.text
    return response.json()


def _line1_water(client: TestClient) -> dict:
    floor = client.get("/api/floor").json()
    water = next(line for line in floor["lines"] if line["id"] == "L1")["water"]
    return {k: water[k] for k in ("temp_c", "salinity_ppt", "ph", "omega_arag", "do_mgl")}


def _save_payload(analysis: dict, water: dict) -> dict:
    return {
        "tank_id": "T-03",
        "sampled_at": datetime.now().replace(microsecond=0).isoformat(),
        "photos": [{"token": analysis["token"], "detections": analysis["detections"]}],
        "sample": {"bucket_l": 20, "concentration": 50},
        "water": water,
        "notes": "From the test",
    }


def _pending(client: TestClient) -> list[str]:
    groups = client.get("/api/decisions", params={"status": "pending"}).json()["groups"]
    return sorted(f"{item['line_id'] or item['tank_id']}:{item['action']}" for group in groups for item in group["items"])


def test_health(client):
    assert client.get("/api/health").json() == {"ok": True}


def test_demo_floor_starts_with_two_tanks_needing_attention(client):
    floor = client.get("/api/floor").json()
    assert floor["headline"] == "2 tanks need attention now"
    assert floor["is_example"] is True
    assert [c["id"] for c in floor["act_now"]] == ["T-04", "T-05"]
    t03 = next(t for t in floor["tanks"] if t["id"] == "T-03")
    assert t03["level"] == "watch"


def test_the_demo_upload_makes_t03_critical(client):
    analysis = _analyze(client)
    assert analysis["synthetic"] is True  # sha-256 matches fixtures/demo
    assert analysis["calibration"] == "grid"
    assert analysis["um_per_px"] == pytest.approx(1.6, abs=0.02)

    response = client.post("/api/checks", json=_save_payload(analysis, _line1_water(client)))
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["level"] == "critical"
    assert saved["pattern"] == "bacterial"
    assert sorted(d["action"] for d in saved["new_decisions"]) == ["isolate", "restock", "sample_vibrio"]
    assert saved["message"] == "Check saved. T-03 is now Critical. 3 decisions waiting."

    floor = client.get("/api/floor").json()
    assert floor["headline"] == "3 tanks need attention now"
    assert [c["id"] for c in floor["act_now"]] == ["T-03", "T-04", "T-05"]
    assert floor["metrics"]["decisions_waiting"] == 7
    assert floor["summary"].endswith("Separately, T-03 shows a pattern that matches a bacterial outbreak.")

    tank = client.get("/api/tanks/T-03").json()
    assert tank["title"] == "Pattern matches a bacterial outbreak"
    assert tank["actions_left"] == 3
    assert [a["cta"] for a in tank["actions"]] == ["Approve isolation", "Request sampling", "Approve drain and restock"]


def test_saved_check_detail_and_photo(client):
    analysis = _analyze(client)
    saved = client.post("/api/checks", json=_save_payload(analysis, _line1_water(client))).json()
    detail = client.get(f"/api/checks/{saved['check_id']}").json()
    assert detail["level"] == "critical"
    assert detail["snapshot"]["title"] == "Pattern matches a bacterial outbreak"
    assert detail["photos"][0]["synthetic"] is True
    assert len(detail["photos"][0]["detections"]) == len(analysis["detections"])
    assert detail["water"]["omega_arag"] == pytest.approx(2.9)
    assert detail["notes"] == "From the test"
    image = client.get(detail["photos"][0]["url"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert client.get(analysis["url"]).status_code == 404  # moved out of uploads


def test_approve_then_undo(client):
    analysis = _analyze(client)
    saved = client.post("/api/checks", json=_save_payload(analysis, _line1_water(client))).json()
    decision_id = next(d["id"] for d in saved["new_decisions"] if d["action"] == "isolate")

    approved = client.post(f"/api/decisions/{decision_id}/approve", json={"note": "Done"}).json()
    assert approved["status"] == "approved"
    assert approved["decided_by"] == "Dana Ortiz"
    assert approved["note"] == "Done"
    assert approved["done_text"] == "Isolation approved"
    assert approved["decided_text"].startswith("Dana Ortiz · Today")
    assert "T-03:isolate" not in _pending(client)

    undone = client.post(f"/api/decisions/{decision_id}/undo").json()
    assert undone["status"] == "pending"
    assert undone["decided_by"] is None and undone["decided_at"] is None and undone["note"] is None
    assert "T-03:isolate" in _pending(client)


def test_dismiss(client):
    decision_id = client.get("/api/decisions", params={"status": "pending"}).json()["groups"][0]["items"][0]["id"]
    dismissed = client.post(f"/api/decisions/{decision_id}/dismiss", json={}).json()
    assert dismissed["status"] == "dismissed"
    assert dismissed["decided_at"] is not None


def test_saving_the_same_check_twice_does_not_duplicate_decisions(client):
    water = _line1_water(client)
    first = client.post("/api/checks", json=_save_payload(_analyze(client), water)).json()
    before = _pending(client)
    # Same photo analyzed again and saved as a new check
    second = client.post("/api/checks", json=_save_payload(_analyze(client), water)).json()
    assert second["check_id"] != first["check_id"]
    assert second["new_decisions"] == []
    assert _pending(client) == before


def test_the_same_upload_token_saved_twice_makes_one_check(client):
    water = _line1_water(client)
    payload = _save_payload(_analyze(client), water)
    first = client.post("/api/checks", json=payload).json()
    again = client.post("/api/checks", json=payload)
    assert again.status_code == 201
    assert again.json()["check_id"] == first["check_id"]
    assert again.json()["duplicate"] is True
    with Session(db.get_engine()) as session:
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1021")).one()
        assert len(list(session.exec(select(models.Check).where(models.Check.batch_id == batch.id)))) == 5


def test_no_api_response_contains_the_key(client, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    analysis = _analyze(client)
    saved = client.post("/api/checks", json=_save_payload(analysis, _line1_water(client)))
    responses = [
        saved,
        client.get("/api/health"),
        client.get("/api/floor"),
        client.get("/api/tanks"),
        client.get("/api/tanks/T-03"),
        client.get("/api/checks"),
        client.get(f"/api/checks/{saved.json()['check_id']}"),
        client.get("/api/decisions"),
        client.get("/api/samples"),
        client.get("/api/openapi.json"),
        client.post("/api/summarize", json={"detections": [], "sample": {}}),
    ]
    for path in ("/api/claude/status", "/api/photos/tree"):
        responses.append(client.get(path))
    for response in responses:
        assert "sk-ant" not in response.text, response.request.url
    assert FAKE_KEY == os.environ["ANTHROPIC_API_KEY"]


def test_summarize_updates_counts_and_the_estimate(client):
    analysis = _analyze(client)
    body = {
        "detections": analysis["detections"], "um_per_px": analysis["um_per_px"],
        "photo_volume_ml": analysis["photo_volume_ml"], "sample": {"bucket_l": 20, "concentration": 50}, "tank_id": "T-03",
    }
    before = client.post("/api/summarize", json=body).json()
    assert before["summary"]["n_dead"] >= 14
    assert before["estimate"]["stocked"] == 10_000_000
    assert 3.5e6 < before["estimate"]["live_est"] < 4.5e6

    live = next(d for d in body["detections"] if d["cls"] == "live" and d["clump_n"] == 1)
    live["cls"] = "dead"
    live["source"] = "corrected"
    after = client.post("/api/summarize", json=body).json()
    assert after["summary"]["n_dead"] == before["summary"]["n_dead"] + 1
    assert after["estimate"]["live_est"] < before["estimate"]["live_est"]

    body["sample"]["concentration"] = 5
    assert client.post("/api/summarize", json=body).json()["estimate"]["over_stocked"] is True


def test_patch_corrections_recompute_and_reassess(client):
    water = _line1_water(client)
    saved = client.post("/api/checks", json=_save_payload(_analyze(client), water)).json()
    detail = client.get(f"/api/checks/{saved['check_id']}").json()
    photo = detail["photos"][0]
    dets = photo["detections"]
    for det in dets:
        if det["cls"] == "dead":
            det["cls"] = "live"
            det["source"] = "corrected"
    patched = client.patch(f"/api/checks/{saved['check_id']}/photos/{photo['id']}/detections", json={"detections": dets})
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["n_dead"] == 0
    assert body["pct_dead"] == 0
    assert body["level"] != "critical" or "dead" not in body["severities"]
    corrected = [d for d in body["photos"][0]["detections"] if d["source"] == "corrected"]
    assert corrected and all(d["auto_cls"] == "dead" for d in corrected)


def test_a_png_and_its_rescale_find_the_same_objects(client):
    import cv2

    picture = cv2.imread(str(config.FIXTURES_DIR / "slides" / "slide-low-omega.jpg"))
    ok, encoded = cv2.imencode(".png", picture)
    assert ok
    first = client.post("/api/analyze", files={"file": ("x.png", encoded.tobytes(), "image/png")}).json()
    second = client.post(f"/api/analyze/{first['token']}/scale", json={"um_per_px": 1.6}).json()
    assert [(d["id"], round(d["cx"]), round(d["cy"])) for d in first["detections"]] == [
        (d["id"], round(d["cx"]), round(d["cy"])) for d in second["detections"]
    ]


def test_correcting_an_earlier_check_only_changes_it_and_later_ones(client):
    with Session(db.get_engine()) as session:
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1021")).one()
        rows = list(session.exec(select(models.Check).where(models.Check.batch_id == batch.id).order_by(models.Check.sampled_at)))
        first, second = rows[0], rows[1]
        first_level, first_signals = first.level, first.signals
        second_id = second.id
    detail = client.get(f"/api/checks/{second_id}").json()
    photo = detail["photos"][0]
    dets = photo["detections"]
    for det in dets[:30]:
        det["cls"] = "dead"
        det["source"] = "corrected"
    assert client.patch(f"/api/checks/{second_id}/photos/{photo['id']}/detections", json={"detections": dets}).status_code == 200
    with Session(db.get_engine()) as session:
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1021")).one()
        rows = list(session.exec(select(models.Check).where(models.Check.batch_id == batch.id).order_by(models.Check.sampled_at)))
        assert rows[0].level == first_level and rows[0].signals == first_signals
        assert rows[1].level == "critical"


def test_samples(client):
    samples = client.get("/api/samples").json()["samples"]
    names = {s["name"] for s in samples}
    assert names == {"t03-today", "slide-healthy-umbo", "slide-vibrio-suspect", "slide-low-omega", "slide-d-stage", "slide-eyed"}
    result = client.post("/api/samples/slide-low-omega/analyze").json()
    assert result["synthetic"] is True
    assert result["calibration"] == "none"
    assert result["um_per_px"] is None
    assert client.get("/api/samples/slide-eyed/image").status_code == 200
    assert client.get("/api/samples/nope/image").status_code == 404
    assert client.post("/api/samples/..%2F..%2Freal/analyze").status_code == 404


def _set_settings(**values) -> None:
    with Session(db.get_engine()) as session:
        hatchery = session.get(models.Hatchery, 1)
        hatchery.settings = {**hatchery.settings, **values}
        session.add(hatchery)
        session.commit()


def test_the_hatcherys_counting_chamber_sets_the_scale_and_volume(client):
    standard = _analyze(client)
    assert standard["calibration"] == "grid"
    _set_settings(grid_square_um=500.0, chamber_depth_mm=0.5)
    small = _analyze(client)
    assert small["calibration"] == "grid"
    assert small["grid_spacing_px"] == pytest.approx(standard["grid_spacing_px"])
    assert small["um_per_px"] == pytest.approx(standard["um_per_px"] / 2, rel=1e-3)
    assert small["photo_volume_ml"] == pytest.approx(standard["photo_volume_ml"] / 8, rel=1e-3)
    halved = [(d["length_um"] / 2, e["length_um"]) for d, e in zip(standard["detections"], small["detections"], strict=True)]
    assert halved and all(e == pytest.approx(d, abs=0.06) for d, e in halved)


def test_manual_scale_on_an_uncalibrated_photo(client):
    result = client.post("/api/samples/slide-low-omega/analyze").json()
    scaled = client.post(f"/api/analyze/{result['token']}/scale", json={"um_per_px": 1.6}).json()
    assert scaled["calibration"] == "manual"
    assert scaled["um_per_px"] == pytest.approx(1.6)
    assert scaled["photo_volume_ml"] == pytest.approx(0.0049152)
    assert any(d["length_um"] for d in scaled["detections"])


def test_a_file_that_is_not_a_photo_is_refused(client):
    response = client.post("/api/analyze", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 422
    assert "JPG, PNG or HEIC" in response.json()["detail"]


def test_a_png_is_accepted(client):
    import cv2
    import numpy as np

    canvas = np.full((400, 600, 3), 225, dtype=np.uint8)
    cv2.circle(canvas, (300, 200), 50, (60, 90, 120), -1)
    ok, encoded = cv2.imencode(".png", canvas)
    assert ok
    response = client.post("/api/analyze", files={"file": ("x.png", encoded.tobytes(), "image/png")})
    assert response.status_code == 200
    assert response.json()["synthetic"] is False
    assert client.get(response.json()["url"]).headers["content-type"] == "image/jpeg"


def test_an_iphone_heic_photo_is_accepted(client):
    import io

    import cv2
    import numpy as np
    import pillow_heif
    from PIL import Image

    canvas = np.full((400, 600, 3), 225, dtype=np.uint8)
    cv2.circle(canvas, (300, 200), 50, (60, 90, 120), -1)
    heic = io.BytesIO()
    pillow_heif.from_pillow(Image.fromarray(canvas[:, :, ::-1])).save(heic, quality=90)
    response = client.post("/api/analyze", files={"file": ("IMG_0001.HEIC", heic.getvalue(), "image/heic")})
    assert response.status_code == 200
    body = response.json()
    assert (body["width"], body["height"]) == (600, 400)
    assert len([d for d in body["detections"] if d["cls"] != "ignore"]) == 1
    stored = client.get(body["url"])
    assert stored.headers["content-type"] == "image/jpeg"
    assert cv2.imdecode(np.frombuffer(stored.content, np.uint8), cv2.IMREAD_COLOR).shape == (400, 600, 3)


def test_save_refusals(client):
    assert client.post("/api/checks", json={"tank_id": "T-99", "photos": []}).status_code == 422
    empty = client.post("/api/checks", json={"tank_id": "T-09", "photos": []})
    assert empty.status_code == 422 and "no active batch" in empty.json()["detail"]
    no_photo = client.post("/api/checks", json={"tank_id": "T-03", "photos": []})
    assert no_photo.status_code == 422
    expired = client.post("/api/checks", json={"tank_id": "T-03", "photos": [{"token": "0" * 32, "detections": []}]})
    assert expired.status_code == 422 and "expired" in expired.json()["detail"]
    future = (datetime.now() + timedelta(days=2)).isoformat()
    analysis = _analyze(client)
    payload = _save_payload(analysis, {})
    payload["sampled_at"] = future
    assert client.post("/api/checks", json=payload).status_code == 422


def test_batches_start_and_close(client):
    started = client.post("/api/batches", json={"tank_id": "S-02", "code": "NW-2000", "spawn_date": "2026-01-01", "stocked": 1000000})
    assert started.status_code == 201, started.text
    assert client.post("/api/batches", json={"tank_id": "S-02", "code": "X", "spawn_date": "2026-01-01", "stocked": 5}).status_code == 409
    batch_id = started.json()["id"]
    closed = client.post(f"/api/batches/{batch_id}/close", json={"outcome": "harvested"})
    assert closed.status_code == 200, closed.text
    assert client.post(f"/api/batches/{batch_id}/close", json={"outcome": "harvested"}).status_code == 409
    floor = client.get("/api/floor").json()
    assert next(t for t in floor["tanks"] if t["id"] == "S-02")["level"] == "empty"


def test_closing_a_batch_ends_its_open_tank_decisions_but_not_the_line_ones(client):
    tank = client.get("/api/tanks/T-04").json()
    client.post(f"/api/batches/{tank['batch']['id']}/close", json={"outcome": "crashed", "note": "Lost it"})
    pending = _pending(client)
    assert "L2:buffer_line" in pending
    other = client.get("/api/tanks/T-02").json()
    client.post(f"/api/batches/{other['batch']['id']}/close", json={"outcome": "discarded"})
    assert "T-02:screen" not in _pending(client)


def test_the_database_is_not_served(client):
    assert client.get("/api/files/thetis.db").status_code == 404
    assert client.get("/api/files/photos/../thetis.db").status_code == 404
    assert client.get("/api/files/uploads/../thetis.db").status_code == 404


def test_old_uploads_are_deleted(client):
    import time

    from app.services.uploads import clean_old_uploads

    analysis = _analyze(client)
    path = config.uploads_dir() / f"{analysis['token']}.jpg"
    assert path.exists()
    removed = clean_old_uploads(now=time.time() + 25 * 3600)
    assert removed >= 2 and not path.exists()


def test_photo_tree(client):
    tree = client.get("/api/photos/tree").json()
    assert [room["name"] for room in tree["rooms"]] == ["Larval room A", "Larval room B", "Setting room"]
    room_a = tree["rooms"][0]
    t03 = next(t for t in room_a["tanks"] if t["id"] == "T-03")
    assert t03["n_checks"] == 4 and t03["n_photos"] == 4
    assert t03["footer"].startswith("Spawned ") and t03["footer"].endswith("stocked 10.0M larvae")
    newest = t03["checks"][0]
    assert newest["summary"] == "9% dead · 126 µm"
    assert newest["level"] == "watch"
    assert newest["thumb_url"].startswith("/api/files/photos/")
    assert client.get(newest["thumb_url"]).status_code == 200
    assert room_a["n_photos"] == sum(t["n_photos"] for t in room_a["tanks"])
    notes = {t["id"]: t["note"] for room in tree["rooms"] for t in room["tanks"]}
    assert notes["T-04"] == "Day 6 · Ω 1.4"
    assert notes["T-06"] == "Day 3 · line 2"
    assert notes["T-02"] == "Day 11 · size spread"
    assert notes["T-10"] == "Day 8 · slow growth"
    assert notes["T-01"] == "Day 14 · 231 µm"
    assert notes["T-09"] == "Cleaning"


def test_checks_list_filters(client):
    everything = client.get("/api/checks").json()["checks"]
    assert len(everything) == 49
    assert everything[0]["sampled_at"] >= everything[-1]["sampled_at"]
    t03 = client.get("/api/checks", params={"tank": "T-03"}).json()["checks"]
    assert len(t03) == 4 and all(row["tank_id"] == "T-03" for row in t03)
    room_b = client.get("/api/checks", params={"room": "B"}).json()["checks"]
    assert room_b and all(row["room_id"] == "B" for row in room_b)


def test_tank_detail_of_an_empty_tank(client):
    tank = client.get("/api/tanks/T-09").json()
    assert tank["level"] == "empty"
    assert tank["reason"] == "Empty. Being cleaned."
    assert tank["forecast"] == "No batch in this tank."
    assert tank["batch"] is None and tank["latest_check"] is None and tank["condition"] == []
    assert tank["past_batches"][0]["outcome"] == "moved_to_setting"
    assert client.get("/api/tanks/T-99").status_code == 404


def test_correcting_a_saved_check_keeps_the_estimate_formula(client):
    """Edge objects count 0.5, so an untouched re-save must leave the estimate exactly as it was."""
    analysis = client.post("/api/samples/slide-healthy-umbo/analyze").json()
    payload = _save_payload(analysis, {})
    # Force some edge objects, so count_for_estimate differs from live + abnormal
    alive = [d for d in analysis["detections"] if d["cls"] in ("live", "abnormal")]
    for det in alive[:3]:
        det["touches_edge"] = True
    saved = client.post("/api/checks", json=payload).json()
    detail = client.get(f"/api/checks/{saved['check_id']}").json()
    photo = detail["photos"][0]
    before = detail["live_est"]
    patched = client.patch(f"/api/checks/{saved['check_id']}/photos/{photo['id']}/detections", json={"detections": photo["detections"]})
    assert patched.status_code == 200
    assert patched.json()["live_est"] == pytest.approx(before)

    expected = sum(0.5 if d["touches_edge"] else d["clump_n"] for d in photo["detections"] if d["cls"] in ("live", "abnormal"))
    volume, bucket, concentration = detail["photo_volume_ml"], detail["bucket_l"], detail["concentration"]
    assert before == pytest.approx(expected / (volume * concentration) * bucket * 1000)


def test_floor_on_an_empty_database_does_not_crash():
    db.init_db()
    db.drop_hatchery_tables()
    db.init_db()
    with TestClient(app) as test_client:
        floor = test_client.get("/api/floor")
        assert floor.status_code == 200, floor.text
        body = floor.json()
        assert body["seeded"] is False and body["tanks"] == [] and body["default_tank"] is None
        assert body["headline"] == "All tanks tracking normally"
        assert test_client.get("/api/checks").json() == {"checks": []}
        assert test_client.get("/api/decisions").json()["counts"]["all"] == 0
        assert test_client.get("/api/photos/tree").json() == {"rooms": []}


def test_a_pilot_with_no_example_data_gets_empty_answers_not_errors():
    db.init_db()
    db.drop_hatchery_tables()
    db.init_db()
    with TestClient(app) as test_client:
        assert test_client.get("/api/tanks").json() == {"tanks": []}
        advisor = test_client.get("/api/advisor")
        assert advisor.status_code == 200, advisor.text
        page = advisor.json()
        assert page["seeded"] is False and page["risks"] == [] and page["opportunities"] == []
        assert page["headline"] == "Nothing to act on right now" and page["forecast"]["rows"] == []
        assert test_client.get("/api/decisions", params={"status": "pending"}).json()["groups"] == []
        assert test_client.get("/api/claude/status").status_code == 200
        settings = test_client.get("/api/settings").json()
        assert settings["show_doses"] is False and settings["microscope_presets"] == []
        assert test_client.get("/api/tanks/T-01").status_code == 404
        assert test_client.get("/api/checks/1").status_code == 404
        # A photo can still be tried out; saving it needs a tank
        with DEMO_PHOTO.open("rb") as handle:
            analysis = test_client.post("/api/analyze", files={"file": ("t03-today.jpg", handle, "image/jpeg")})
        assert analysis.status_code == 200, analysis.text
        unsaved = test_client.post("/api/checks", json=_save_payload(analysis.json(), {}))
        assert unsaved.status_code == 422 and unsaved.json()["detail"] == "No tank called T-03."
        refused = test_client.patch("/api/settings", json={"show_doses": True})
        assert refused.status_code == 422 and refused.json()["detail"] == "No hatchery set up yet."


def test_analyze_returns_the_fields_the_spec_names(client):
    body = _analyze(client)
    for key in ("token", "width", "height", "um_per_px", "calibration", "photo_volume_ml", "detections", "summary"):
        assert key in body, key
    assert body["summary"]["n_dead"] == sum(1 for d in body["detections"] if d["cls"] == "dead")
    assert body["summary"]["mean_len_um"] == pytest.approx(128, abs=4)


@pytest.mark.parametrize("width,height,value", [(1, 1, 200), (8, 8, 255), (40, 30, 0), (2000, 1500, 128), (600, 20, 90)])
def test_odd_images_do_not_crash_the_engine(client, width, height, value):
    import cv2
    import numpy as np

    canvas = np.full((height, width, 3), value, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", canvas)
    assert ok
    response = client.post("/api/analyze", files={"file": ("blank.png", encoded.tobytes(), "image/png")})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["width"] == width and body["height"] == height
    assert body["calibration"] == "none"


def test_a_check_with_no_larvae_found_can_be_saved_and_read_back(client):
    import cv2
    import numpy as np

    ok, encoded = cv2.imencode(".jpg", np.full((900, 1200, 3), 225, dtype=np.uint8))
    assert ok
    analysis = client.post("/api/analyze", files={"file": ("blank.jpg", encoded.tobytes(), "image/jpeg")}).json()
    saved = client.post("/api/checks", json=_save_payload(analysis, {}))
    assert saved.status_code == 201, saved.text
    detail = client.get(f"/api/checks/{saved.json()['check_id']}").json()
    assert detail["n_counted"] == 0 and detail["live_est"] is None and detail["survival"] is None
    assert client.get("/api/floor").status_code == 200
    tank = client.get("/api/tanks/T-03").json()
    assert tank["live_text"] == "—" and tank["survival_text"] == "—"
    assert client.get("/api/photos/tree").status_code == 200


def test_a_backdated_check_reassesses_only_itself_and_later_checks(client):
    with Session(db.get_engine()) as session:
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1021")).one()
        rows = list(session.exec(select(models.Check).where(models.Check.batch_id == batch.id).order_by(models.Check.sampled_at)))
        first_snapshot = (rows[0].level, rows[0].signals)
        between = rows[1].sampled_at + timedelta(hours=26)
    analysis = _analyze(client)
    payload = _save_payload(analysis, {})
    payload["sampled_at"] = between.isoformat()
    assert client.post("/api/checks", json=payload).status_code == 201
    with Session(db.get_engine()) as session:
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1021")).one()
        rows = list(session.exec(select(models.Check).where(models.Check.batch_id == batch.id).order_by(models.Check.sampled_at)))
        assert (rows[0].level, rows[0].signals) == first_snapshot
        assert len(rows) == 5
        assert all(row.level is not None for row in rows)


def _photo_with_larvae(client, sample: str) -> dict:
    return client.post(f"/api/samples/{sample}/analyze").json()


def test_a_photo_with_no_scale_does_not_inflate_the_estimate(client):
    scaled = _photo_with_larvae(client, "slide-healthy-umbo")
    unscaled = _photo_with_larvae(client, "slide-low-omega")
    assert scaled["photo_volume_ml"] and unscaled["photo_volume_ml"] is None

    alone = client.post("/api/checks", json=_save_payload(scaled, {})).json()
    only_scaled = client.get(f"/api/checks/{alone['check_id']}").json()

    run_seed(full=False, reset=True)
    scaled = _photo_with_larvae(client, "slide-healthy-umbo")
    unscaled = _photo_with_larvae(client, "slide-low-omega")
    payload = _save_payload(scaled, {})
    payload["photos"].append({"token": unscaled["token"], "detections": unscaled["detections"]})
    saved = client.post("/api/checks", json=payload).json()
    both = client.get(f"/api/checks/{saved['check_id']}").json()

    assert both["n_counted"] > only_scaled["n_counted"]  # counts include every photo
    assert both["live_est"] == pytest.approx(only_scaled["live_est"])  # the estimate only uses scaled ones

    # Correcting the unscaled photo must leave the estimate alone too
    photo = next(p for p in both["photos"] if p["volume_ml"] is None)
    dets = photo["detections"]
    target = next(d for d in dets if d["cls"] == "live")
    target["cls"] = "dead"
    target["source"] = "corrected"
    patched = client.patch(f"/api/checks/{saved['check_id']}/photos/{photo['id']}/detections", json={"detections": dets}).json()
    assert patched["live_est"] == pytest.approx(only_scaled["live_est"])


def test_summarize_can_leave_unscaled_photos_out_of_the_estimate(client):
    scaled = _photo_with_larvae(client, "slide-healthy-umbo")
    unscaled = _photo_with_larvae(client, "slide-low-omega")
    body = {
        "detections": scaled["detections"] + unscaled["detections"], "um_per_px": scaled["um_per_px"],
        "photo_volume_ml": scaled["photo_volume_ml"], "sample": {"bucket_l": 20, "concentration": 50}, "tank_id": "T-01",
    }
    inflated = client.post("/api/summarize", json=body).json()
    body["estimate_detections"] = scaled["detections"]
    right = client.post("/api/summarize", json=body).json()
    alone = client.post("/api/summarize", json={**body, "detections": scaled["detections"], "estimate_detections": None}).json()
    assert right["estimate"]["live_est"] == pytest.approx(alone["estimate"]["live_est"])
    assert right["estimate"]["live_est"] < inflated["estimate"]["live_est"]
    assert right["summary"]["n_live"] > alone["summary"]["n_live"]


def test_a_failed_save_leaves_the_upload_in_place_and_no_stray_files(client, monkeypatch):
    from app.services import decisions as decision_service

    analysis = _analyze(client)
    payload = _save_payload(analysis, _line1_water(client))
    upload = config.uploads_dir() / f"{analysis['token']}.jpg"

    def boom(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(decision_service, "create_missing", boom)
    with pytest.raises(RuntimeError):
        client.post("/api/checks", json=payload)
    monkeypatch.undo()

    assert upload.exists()
    with Session(db.get_engine()) as session:
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1021")).one()
        assert len(list(session.exec(select(models.Check).where(models.Check.batch_id == batch.id)))) == 4
    stray = [p for p in config.photos_dir().rglob("*.jpg") if p.name.startswith("50")]
    assert not stray

    retry = client.post("/api/checks", json=payload)
    assert retry.status_code == 201, retry.text
    assert retry.json()["level"] == "critical"
    assert not upload.exists()


def test_correcting_outlines_does_not_reopen_answered_decisions(client):
    saved = client.post("/api/checks", json=_save_payload(_analyze(client), _line1_water(client))).json()
    decision_id = next(d["id"] for d in saved["new_decisions"] if d["action"] == "restock")
    client.post(f"/api/decisions/{decision_id}/dismiss", json={})
    before = _pending(client)

    detail = client.get(f"/api/checks/{saved['check_id']}").json()
    photo = detail["photos"][0]
    dets = photo["detections"]
    next(d for d in dets if d["cls"] == "live")["cls"] = "abnormal"
    assert client.patch(f"/api/checks/{saved['check_id']}/photos/{photo['id']}/detections", json={"detections": dets}).status_code == 200
    assert _pending(client) == before
    assert "T-03:restock" not in _pending(client)


def test_a_correction_can_still_add_a_newly_recommended_action(client):
    saved = client.post("/api/checks", json=_save_payload(_analyze(client), _line1_water(client))).json()
    detail = client.get(f"/api/checks/{saved['check_id']}").json()
    photo = detail["photos"][0]
    dets = photo["detections"]
    for det in dets:
        if det["cls"] == "live":
            det["cls"] = "dead"  # dead now passes 40%, which adds "discard"
    assert client.patch(f"/api/checks/{saved['check_id']}/photos/{photo['id']}/detections", json={"detections": dets}).status_code == 200
    assert "T-03:discard" in _pending(client)


def test_undo_refuses_a_second_pending_copy(client):
    saved = client.post("/api/checks", json=_save_payload(_analyze(client), _line1_water(client))).json()
    first_id = next(d["id"] for d in saved["new_decisions"] if d["action"] == "isolate")
    client.post(f"/api/decisions/{first_id}/approve", json={})
    # The next check recommends it again
    again = client.post("/api/checks", json=_save_payload(_analyze(client), _line1_water(client))).json()
    assert any(d["action"] == "isolate" for d in again["new_decisions"])
    refused = client.post(f"/api/decisions/{first_id}/undo")
    assert refused.status_code == 409
    assert "already waiting" in refused.json()["detail"]
    assert _pending(client).count("T-03:isolate") == 1


def test_undo_refuses_to_reopen_a_closed_batch(client):
    tank = client.get("/api/tanks/T-02").json()
    decision_id = next(a["id"] for a in tank["actions"] if a["action"] == "screen")
    client.post(f"/api/batches/{tank['batch']['id']}/close", json={"outcome": "discarded"})
    refused = client.post(f"/api/decisions/{decision_id}/undo")
    assert refused.status_code == 409
    assert "closed" in refused.json()["detail"]
    assert "T-02:screen" not in _pending(client)


def test_line_water_does_not_mix_in_old_chemistry(client):
    with Session(db.get_engine()) as session:
        # Today's only reading on line 1 is a temperature. Everything else is at least a day older.
        batch = session.exec(select(models.Batch).where(models.Batch.code == "NW-1027")).one()
        session.add(models.Check(batch_id=batch.id, tank_id="T-08", sampled_at=datetime.now(), temp_c=26.0, level="ok"))
        for check in session.exec(select(models.Check).where(models.Check.tank_id != "T-08")):
            if check.tank_id in ("T-01", "T-02", "T-03", "T-07", "T-10", "S-01"):
                check.sampled_at = check.sampled_at - timedelta(days=3)
                session.add(check)
        old = session.exec(select(models.Check).where(models.Check.tank_id == "T-08", models.Check.temp_c == 25.0)).one()
        old.sampled_at = old.sampled_at - timedelta(days=3)
        session.add(old)
        session.commit()
    line1 = next(line for line in client.get("/api/floor").json()["lines"] if line["id"] == "L1")
    assert line1["water"]["temp_c"] == pytest.approx(26.0)
    assert line1["omega"] is None and line1["ph"] is None
    assert line1["reading_text"] == "No readings"


def test_line_water_still_fills_gaps_from_the_same_day(client):
    line2 = next(line for line in client.get("/api/floor").json()["lines"] if line["id"] == "L2")
    assert line2["omega"] == pytest.approx(1.4)
    assert line2["ph"] == pytest.approx(7.62)  # T-04's, 20 minutes before the newest check, which had no pH


def test_tank_view_carries_the_chart_guides(client):
    guides = client.get("/api/tanks/T-04").json()["chart_guides"]
    assert guides == {"dead_watch": 10.0, "dead_critical": 20.0, "omega_target": 2.0}
