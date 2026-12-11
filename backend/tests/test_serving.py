"""One process serves the API and the built frontend."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def dist(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("outside")
    monkeypatch.setattr(config, "frontend_dist", lambda: tmp_path)
    return tmp_path


def test_the_built_frontend_is_served_with_client_routes(client, dist):
    for path in ("/", "/tanks/T-03", "/checks/new", "/decisions"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.text == "<!doctype html><div id=root></div>"
        assert response.headers["cache-control"] == "no-cache"
    asset = client.get("/assets/index-abc123.js")
    assert asset.text == "console.log(1)"
    assert "immutable" in asset.headers["cache-control"]
    assert client.get("/favicon.svg").text == "<svg/>"


def test_missing_assets_and_api_paths_are_not_the_page(client, dist):
    assert client.get("/assets/index-old.js").status_code == 404
    response = client.get("/api/nowhere")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
    assert client.post("/api/nowhere").status_code == 404
    assert client.post("/api/floor").status_code == 405
    assert client.get("/..%2Fsecret.txt").text != "outside"


def test_without_a_build_there_is_no_page(client, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "frontend_dist", lambda: tmp_path / "dist")
    assert client.get("/").status_code == 404
    assert client.get("/api/health").json() == {"ok": True}


def test_server_address_comes_from_the_environment(monkeypatch):
    for name in ("THETIS_HOST", "THETIS_PORT", "PORT"):
        monkeypatch.delenv(name, raising=False)
    assert (config.server_host(), config.server_port()) == ("127.0.0.1", 8000)
    monkeypatch.setenv("PORT", "10000")
    assert config.server_port() == 10000
    monkeypatch.setenv("THETIS_PORT", "8080")
    monkeypatch.setenv("THETIS_HOST", "0.0.0.0")
    assert (config.server_host(), config.server_port()) == ("0.0.0.0", 8080)
