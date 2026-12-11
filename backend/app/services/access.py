"""Shared access code for a pilot. The only module that reads THETIS_ACCESS_CODE.

With no code set the app is open, as on localhost. With one, every /api route except OPEN_PATHS needs a
session cookie, which POST /api/session issues for the right code. The cookie holds its issue time,
signed with a key made from a random secret in the data folder and the code, so a stolen cookie
doesn't reveal the code and changing the code signs everyone out.
"""
from __future__ import annotations

import functools
import hashlib
import hmac
import math
import os
import secrets
import threading
import time as clock
from pathlib import Path

from app import config

OPEN_PATHS = frozenset({"/api/health", "/api/session"})
_ALL_CLIENTS = "*"

_failures: dict[str, list[float]] = {}
_lock = threading.Lock()


def _code() -> bytes:
    return os.environ.get("THETIS_ACCESS_CODE", "").strip().encode()


def required() -> bool:
    return bool(_code())


def gated(path: str) -> bool:
    return required() and (path == "/api" or path.startswith("/api/")) and path not in OPEN_PATHS


def code_matches(attempt: str) -> bool:
    code = _code()
    given = hashlib.sha256(attempt.strip().encode()).digest()
    return bool(code) and hmac.compare_digest(given, hashlib.sha256(code).digest())


@functools.cache
def _secret_at(path: Path) -> bytes:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as handle:
                handle.write(secrets.token_bytes(32))
    return path.read_bytes()


def _secret() -> bytes:
    return _secret_at(config.data_dir() / "session.key")


def _signature(issued: str) -> str:
    key = hmac.new(_secret(), _code(), hashlib.sha256).digest()
    return hmac.new(key, issued.encode(), hashlib.sha256).hexdigest()


def new_token() -> str:
    issued = str(int(clock.time()))
    return f"{issued}.{_signature(issued)}"


def token_valid(token: str) -> bool:
    issued, _, signature = token.partition(".")
    if not (issued.isascii() and issued.isdigit()) or not required():
        return False
    age_s = clock.time() - int(issued)
    return 0 <= age_s <= config.SESSION_MAX_AGE_S and hmac.compare_digest(signature, _signature(issued))


def _recent(key: str, now: float) -> list[float]:
    times = [t for t in _failures.get(key, []) if now - t < config.SIGN_IN_WINDOW_S]
    if times:
        _failures[key] = times
    else:
        _failures.pop(key, None)
    return times


def retry_after_s(client: str) -> int:
    """Seconds until this client may try a code again; 0 when it may try now."""
    now = clock.monotonic()
    wait = 0.0
    with _lock:
        for key, limit in ((client, config.SIGN_IN_MAX_FAILURES), (_ALL_CLIENTS, config.SIGN_IN_MAX_FAILURES_ALL)):
            times = _recent(key, now)
            if len(times) >= limit:
                wait = max(wait, times[-limit] + config.SIGN_IN_WINDOW_S - now)
    return math.ceil(wait)


def record_failure(client: str) -> None:
    now = clock.monotonic()
    with _lock:
        for key in list(_failures):
            _recent(key, now)
        for key in (client, _ALL_CLIENTS):
            _failures.setdefault(key, []).append(now)
