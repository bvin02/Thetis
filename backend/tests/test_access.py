"""The pilot's access-code gate."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.services import access

CODE = "tide-pool-0042"


@pytest.fixture(autouse=True)
def fresh_limits():
    access._failures.clear()
    yield
    access._failures.clear()


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def gated(monkeypatch):
    monkeypatch.setenv("THETIS_ACCESS_CODE", CODE)


def _set_cookie(response) -> str:
    cookies = [c for c in response.headers.get_list("set-cookie") if c.startswith(f"{config.SESSION_COOKIE}=")]
    assert len(cookies) == 1, response.headers
    return cookies[0]


def test_without_a_code_everything_is_open(client, monkeypatch):
    monkeypatch.delenv("THETIS_ACCESS_CODE", raising=False)
    assert client.get("/api/session").json() == {"required": False, "signed_in": True}
    assert client.get("/api/claude/status").status_code == 200
    assert client.post("/api/session", json={"code": "anything"}).json() == {"required": False, "signed_in": True}


def test_with_a_code_api_routes_need_a_session(client, gated):
    assert client.get("/api/session").json() == {"required": True, "signed_in": False}
    for path in ("/api/floor", "/api/claude/status", "/api/decisions", "/api/docs", "/api/openapi.json", "/api/nowhere"):
        response = client.get(path)
        assert response.status_code == 401, path
        assert response.json() == {"detail": "Sign in with the access code."}
    assert client.post("/api/checks", json={}).status_code == 401


def test_health_stays_open(client, gated):
    assert client.get("/api/health").json() == {"ok": True}


def test_a_wrong_code_is_refused_without_a_cookie(client, gated):
    response = client.post("/api/session", json={"code": "tide-pool-0043"})
    assert response.status_code == 401
    assert response.json()["detail"] == "That access code isn't right."
    assert "set-cookie" not in response.headers
    assert client.get("/api/claude/status").status_code == 401


def test_the_right_code_gives_a_cookie_that_works(client, gated):
    response = client.post("/api/session", json={"code": f"  {CODE}\n"})
    assert response.status_code == 200
    assert response.json() == {"required": True, "signed_in": True}
    cookie = _set_cookie(response).lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    assert f"max-age={config.SESSION_MAX_AGE_S}" in cookie
    assert "secure" not in cookie  # plain http, as on localhost
    assert client.get("/api/claude/status").status_code == 200
    assert client.get("/api/session").json() == {"required": True, "signed_in": True}


def test_the_cookie_is_secure_over_https(gated):
    with TestClient(app, base_url="https://thetis.example") as client:
        cookie = _set_cookie(client.post("/api/session", json={"code": CODE})).lower()
        assert "secure" in cookie
        assert client.get("/api/claude/status").status_code == 200


def test_photo_files_need_a_session(client, gated):
    for folder in (config.photos_dir(), config.uploads_dir()):
        (folder / "gate-test.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    paths = ("/api/files/photos/gate-test.jpg", "/api/files/uploads/gate-test.jpg")
    for path in paths:
        assert client.get(path).status_code == 401, path
    client.post("/api/session", json={"code": CODE})
    for path in paths:
        assert client.get(path).content == b"\xff\xd8\xff\xd9", path


@pytest.mark.parametrize(
    "token",
    ["", "not-a-token", "123.abc", f"{int(time.time())}.{'0' * 64}", "-1.abc"],
)
def test_a_forged_cookie_is_refused(client, gated, token):
    client.cookies.set(config.SESSION_COOKIE, token)
    assert client.get("/api/claude/status").status_code == 401


def test_a_cookie_with_other_digits_is_refused(gated):
    issued = f"{int(time.time())}²"
    assert not access.token_valid(f"{issued}.{access._signature(issued)}")


def test_an_expired_cookie_is_refused(client, gated):
    issued = str(int(time.time()) - config.SESSION_MAX_AGE_S - 60)
    client.cookies.set(config.SESSION_COOKIE, f"{issued}.{access._signature(issued)}")
    assert client.get("/api/claude/status").status_code == 401


def test_changing_the_code_signs_everyone_out(client, gated, monkeypatch):
    client.post("/api/session", json={"code": CODE})
    assert client.get("/api/claude/status").status_code == 200
    monkeypatch.setenv("THETIS_ACCESS_CODE", "a-new-code-0099")
    assert client.get("/api/claude/status").status_code == 401


def test_sign_out_clears_the_cookie(client, gated):
    client.post("/api/session", json={"code": CODE})
    response = client.delete("/api/session")
    assert response.json() == {"required": True, "signed_in": False}
    assert 'max-age=0' in _set_cookie(response).lower()
    assert client.get("/api/claude/status").status_code == 401


def test_too_many_wrong_codes_lock_the_client_out(client, gated):
    for _ in range(config.SIGN_IN_MAX_FAILURES):
        assert client.post("/api/session", json={"code": "guess"}).status_code == 401
    response = client.post("/api/session", json={"code": CODE})
    assert response.status_code == 429
    assert 0 < int(response.headers["retry-after"]) <= config.SIGN_IN_WINDOW_S
    assert response.json()["detail"] == "Too many wrong codes. Try again in 15 minutes."
    assert "set-cookie" not in response.headers


def test_wrong_codes_from_many_addresses_lock_sign_in_for_everyone(gated):
    for n in range(config.SIGN_IN_MAX_FAILURES_ALL):
        access.record_failure(f"10.0.0.{n}")
    assert access.retry_after_s("10.0.1.1") > 0
    assert access.retry_after_s("10.0.0.1") > 0


def test_failures_expire_after_the_window(gated, monkeypatch):
    for _ in range(config.SIGN_IN_MAX_FAILURES):
        access.record_failure("10.0.0.1")
    assert access.retry_after_s("10.0.0.1") > 0
    later = time.monotonic() + config.SIGN_IN_WINDOW_S + 1
    monkeypatch.setattr(access.clock, "monotonic", lambda: later)
    assert access.retry_after_s("10.0.0.1") == 0
    access.record_failure("10.0.0.2")
    assert set(access._failures) == {"10.0.0.2", "*"}


def test_an_overlong_code_is_rejected(client, gated):
    assert client.post("/api/session", json={"code": "x" * (config.SIGN_IN_CODE_MAX_CHARS + 1)}).status_code == 422


def test_the_page_loads_before_sign_in(client, gated, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<!doctype html>")
    monkeypatch.setattr(config, "frontend_dist", lambda: tmp_path)
    assert client.get("/tanks/T-03").status_code == 200
