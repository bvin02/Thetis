"""The hatchery settings API, and microscope presets on New check."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.seed import run_seed

NO_GRID_SAMPLE = "slide-low-omega"


@pytest.fixture()
def client():
    run_seed(full=False, reset=True)
    with TestClient(app) as test_client:
        yield test_client


def _analyze_sample(client: TestClient, name: str = NO_GRID_SAMPLE) -> dict:
    response = client.post(f"/api/samples/{name}/analyze")
    assert response.status_code == 200, response.text
    return response.json()


def test_settings_start_from_the_defaults(client):
    settings = client.get("/api/settings").json()
    assert settings == {
        "show_doses": True,  # the example hatchery turns doses on
        "show_pathogen_patterns": True,  # and pathogen names, so the demo story reads as it did
        "grid_square_um": config.DEFAULTS["grid_square_um"],
        "chamber_depth_mm": config.DEFAULTS["chamber_depth_mm"],
        "microscope_presets": [],
    }


def test_changing_the_counting_chamber_and_doses(client):
    changed = client.patch("/api/settings", json={"grid_square_um": 500, "show_doses": False}).json()
    assert changed["grid_square_um"] == 500.0 and changed["show_doses"] is False
    assert changed["chamber_depth_mm"] == config.DEFAULTS["chamber_depth_mm"]  # what wasn't sent stays
    assert client.get("/api/settings").json() == changed
    assert client.get("/api/floor").json()["settings"]["bucket_l"] == 20  # other settings are kept
    for bad in ({"grid_square_um": 0}, {"chamber_depth_mm": -1}, {"show_doses": "maybe"}):
        assert client.patch("/api/settings", json=bad).status_code == 422, bad


def test_saving_and_deleting_presets(client):
    assert client.put("/api/settings/presets/10× objective", json={"um_per_px": 1.6}).status_code == 200
    saved = client.put("/api/settings/presets/4× objective", json={"um_per_px": 4.0}).json()
    assert saved["microscope_presets"] == [
        {"name": "10× objective", "um_per_px": 1.6}, {"name": "4× objective", "um_per_px": 4.0},
    ]
    replaced = client.put("/api/settings/presets/4× objective", json={"um_per_px": 4.1}).json()
    assert replaced["microscope_presets"][1] == {"name": "4× objective", "um_per_px": 4.1}
    assert client.put("/api/settings/presets/x", json={"um_per_px": 0}).status_code == 422
    assert client.put(f"/api/settings/presets/{'x' * 41}", json={"um_per_px": 1.0}).status_code == 422
    assert client.put("/api/settings/presets/%20", json={"um_per_px": 1.0}).status_code == 422
    left = client.delete("/api/settings/presets/10× objective").json()
    assert left["microscope_presets"] == [{"name": "4× objective", "um_per_px": 4.1}]
    assert client.delete("/api/settings/presets/10× objective").status_code == 404


def test_a_preset_scales_a_photo_with_no_grid(client):
    client.put("/api/settings/presets/10×", json={"um_per_px": 1.6})
    client.put("/api/settings/presets/4×", json={"um_per_px": 4.0})
    photo = _analyze_sample(client)
    assert photo["calibration"] == "none"  # with two presets, Thetis can't know which microscope took it
    picked = client.post(f"/api/analyze/{photo['token']}/scale", json={"preset": "10×"}).json()
    assert picked["calibration"] == "preset" and picked["um_per_px"] == pytest.approx(1.6)
    assert picked["photo_volume_ml"] and all(d["length_um"] for d in picked["detections"] if d["cls"] != "ignore")
    assert [d["id"] for d in picked["detections"]] == [d["id"] for d in photo["detections"]]
    assert client.post(f"/api/analyze/{photo['token']}/scale", json={"preset": "40×"}).status_code == 404
    assert client.post(f"/api/analyze/{photo['token']}/scale", json={}).status_code == 422


def test_a_single_preset_is_used_when_no_grid_is_in_view(client):
    client.put("/api/settings/presets/10×", json={"um_per_px": 1.6})
    photo = _analyze_sample(client)
    assert photo["calibration"] == "preset" and photo["um_per_px"] == pytest.approx(1.6)


def test_a_grid_in_view_beats_a_preset(client):
    client.put("/api/settings/presets/10×", json={"um_per_px": 9.0})
    photo = _analyze_sample(client, "slide-healthy-umbo")
    assert photo["calibration"] == "grid" and photo["um_per_px"] != pytest.approx(9.0)
    picked = client.post(f"/api/analyze/{photo['token']}/scale", json={"preset": "10×"}).json()
    assert picked["calibration"] == "grid"
