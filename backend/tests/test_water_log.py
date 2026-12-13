"""The water log: CSV import with a preview, manual readings, undo, and readings counting in the rules."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, db, models
from app.main import app
from app.rules.readings import Reading, newest_values, topped_up
from app.rules.series import CheckData
from app.seed import run_seed
from app.services.advisor import water_by_scope
from app.services.water_log import field_for, parse_datetime, parse_time
from app.services.world import load_world

WATER = config.FIXTURES_DIR / "water"


@pytest.fixture()
def client():
    run_seed(full=False, reset=True)
    with TestClient(app) as test_client:
        yield test_client


def _upload(client: TestClient, path: str, data: bytes, name: str = "log.csv", **form):
    return client.post(f"/api/water/{path}", files={"file": (name, data, "text/csv")}, data=form)


def _example(name: str) -> bytes:
    return (WATER / name).read_bytes()


def _readings() -> list[models.WaterReading]:
    with Session(db.get_engine()) as session:
        return list(session.exec(select(models.WaterReading).order_by(models.WaterReading.measured_at)))


def _problem(result: dict, row: int) -> list[dict]:
    return [p for p in result["problems"] if p["row"] == row]


# ---------------------------------------------------------------- reading a file


@pytest.mark.parametrize(("header", "expected"), [
    ("Date", ("date", False)), ("Time", ("time", False)), ("Date/Time", ("datetime", False)),
    ("Timestamp", ("datetime", False)), ("Tank", ("tank", False)), ("Tank ID", ("tank", False)),
    ("Intake", ("line", False)), ("Seawater line", ("line", False)), ("Tank/Line", ("place", False)),
    ("temp", ("temp_c", False)), ("Temperature (°C)", ("temp_c", False)), ("°C", ("temp_c", False)),
    ("Temp (°F)", ("temp_c", True)), ("temp_f", ("temp_c", True)), ("SAL", ("salinity_ppt", False)),
    ("Salinity (ppt)", ("salinity_ppt", False)), ("PSU", ("salinity_ppt", False)), ("pH (NBS)", ("ph", False)),
    ("Omega", ("omega_arag", False)), ("Ω", ("omega_arag", False)), ("Ω ar", ("omega_arag", False)),
    ("aragonite", ("omega_arag", False)), ("DO", ("do_mgl", False)), ("Dissolved oxygen", ("do_mgl", False)),
    ("O2 (mg/L)", ("do_mgl", False)), ("Alk", ("alkalinity_umol_kg", False)), ("TA", ("alkalinity_umol_kg", False)),
    # Another unit, or another thing: kept out of the core fields, never converted by a guess
    ("DO (% sat)", (None, False)), ("Alk (mg/L CaCO3)", (None, False)), ("Air temp", (None, False)),
    ("Omega calcite", (None, False)), ("Initials", (None, False)),
])
def test_header_variants(header, expected):
    assert field_for(header) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("2026-11-20", (date(2026, 11, 20), None)),
    ("11/20/2026", (date(2026, 11, 20), None)),
    ("11/20/26", (date(2026, 11, 20), None)),
    ("1/2/26", (date(2026, 1, 2), None)),
    ("20-Nov-2026", (date(2026, 11, 20), None)),
    ("2026-11-20T14:15", (date(2026, 11, 20), time(14, 15))),
    ("2026-11-20 8:05", (date(2026, 11, 20), time(8, 5))),
    ("11/20/26 2:15 PM", (date(2026, 11, 20), time(14, 15))),
    ("13/20/2026", None),
    ("soon", None),
])
def test_dates(text, expected):
    assert parse_datetime(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("7:45 AM", time(7, 45)), ("2:15 PM", time(14, 15)), ("2:15pm", time(14, 15)), ("12:05 AM", time(0, 5)),
    ("12:30 p.m.", time(12, 30)), ("06:30", time(6, 30)), ("18:00:30", time(18, 0, 30)), ("0840", time(8, 40)),
    ("8", None), ("13:00 PM", None), ("25:00", None),
])
def test_times(text, expected):
    assert parse_time(text) == expected


def test_preview_of_a_messy_log_shows_the_mapping_and_problems_and_saves_nothing(client):
    response = _upload(client, "preview", _example("example_hatchery_log.csv"))
    assert response.status_code == 200, response.text
    result = response.json()
    fields = {c["header"]: c["field"] for c in result["columns"]}
    assert fields == {
        "Date": "date", "Time": "time", "Tank": "tank", "Temp (C)": "temp_c", "Sal": "salinity_ppt", "pH": "ph",
        "Omega": "omega_arag", "DO (mg/L)": "do_mgl", "NH3 (mg/L)": "extra", "By": None, "Notes": None,
    }
    assert next(c for c in result["columns"] if c["header"] == "By")["note"] == "Not numbers, so it was ignored."
    # 9 data rows, one of them blank: the blank one isn't read and isn't reported
    assert result["rows_read"] == 8
    assert result["rows_ready"] == 7 and result["rows_skipped"] == 1 and result["duplicates"] == 0
    assert _problem(result, 6) == []

    # Separate date and time columns, M/D/YY and 12-hour times
    first = result["rows"][0]
    assert first["row"] == 3 and first["tank_id"] == "T-01" and first["measured_at"] == "2026-11-20T07:45:00"
    assert first["extra"] == {"nh3_mgl": 0.02}
    assert [r["tank_id"] for r in result["rows"][:3]] == ["T-01", "T-03", "T-04"]  # "t3" and "T04" are T-03 and T-04

    # A typo leaves that cell out and keeps the row
    assert _problem(result, 7) == [{"row": 7, "column": "pH", "message": "'7.9.1' isn't a number, so it was left out.",
                                    "kind": "left_out"}]
    typo_row = next(r for r in result["rows"] if r["row"] == 7)
    assert typo_row["ph"] is None and typo_row["omega_arag"] == 2.9

    # An unknown tank skips the row, with the reason
    assert _problem(result, 8) == [{"row": 8, "column": "Tank", "kind": "skipped",
                                    "message": "No tank called 'T-99'. Add it in Setup, then import again."}]

    # An intake reading noted in the tank column goes on the line
    intake = next(r for r in result["rows"] if r["row"] == 9)
    assert intake["tank_id"] is None and intake["line_id"] == "L2" and intake["place_text"] == "Line 2"

    # Out of range: the cell is left out, the rest of the row kept
    assert _problem(result, 10)[0]["message"] == "Salinity ppt 0 is outside 5 to 45, so it was left out."
    unplugged = next(r for r in result["rows"] if r["row"] == 10)
    assert unplugged["salinity_ppt"] is None and unplugged["ph"] == 7.64

    # A missing time is saved at 00:00 and said so
    assert _problem(result, 11)[0]["kind"] == "note"
    assert next(r for r in result["rows"] if r["row"] == 11)["measured_at"] == "2026-11-21T00:00:00"

    assert _readings() == []


def test_fahrenheit_is_converted_and_a_file_without_places_needs_one(client):
    data = _example("example_intake_log_fahrenheit.csv")
    refused = _upload(client, "preview", data)
    assert refused.status_code == 422
    assert refused.json()["detail"] == "This file has no Tank or Line column. Pick the tank or line these readings are from."

    result = _upload(client, "preview", data, line_id="L2").json()
    temp = next(c for c in result["columns"] if c["field"] == "temp_c")
    assert temp["note"] == "Read as °F and saved in °C."
    assert [r["temp_c"] for r in result["rows"]] == [25.0, 26.0, 25.5]
    assert all(r["line_id"] == "L2" for r in result["rows"])
    # Oxygen as % saturation isn't mg/L, so it keeps its own name rather than being converted
    assert result["rows"][0]["do_mgl"] is None and result["rows"][0]["extra"] == {"do_pct_sat": 94.0}
    assert _problem(result, 6)[0]["message"] == "No readings in this row."


def test_semicolons_decimal_commas_and_intake_numbers(client):
    result = _upload(client, "preview", _example("example_line_log_semicolon.csv")).json()
    rows = result["rows"]
    assert [(r["line_id"], r["ph"]) for r in rows] == [("L1", 7.99), ("L2", 7.63), ("L1", 8.01)]
    assert rows[0]["temp_c"] == 25.2 and rows[0]["alkalinity_umol_kg"] == 2210.0
    # 45 is an alkalinity in another unit or a typo: never stored as µmol/kg
    assert rows[2]["alkalinity_umol_kg"] is None
    assert "outside 500 to 5000" in _problem(result, 5)[0]["message"]


def test_files_it_cant_read(client):
    no_header = _upload(client, "preview", b"T-01,25.1,7.9\nT-02,25.3,7.8\n")
    assert no_header.status_code == 422 and "header row with a Date column" in no_header.json()["detail"]
    no_values = _upload(client, "preview", b"Date,Tank,Initials\n11/20/26,T-01,DO\n")
    assert no_values.status_code == 422 and "column of readings" in no_values.json()["detail"]
    assert _upload(client, "preview", b"").status_code == 422
    future = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
    result = _upload(client, "preview", f"Date and time,Tank,pH\n{future},T-01,7.9\n".encode()).json()
    assert result["rows_ready"] == 0 and _problem(result, 2)[0]["message"] == "The date is in the future."


def test_a_file_over_the_size_limit_is_refused(client, monkeypatch):
    monkeypatch.setattr(config, "WATER_LOG_MAX_BYTES", 100)
    response = _upload(client, "preview", _example("example_hatchery_log.csv"))
    assert response.status_code == 413


# ---------------------------------------------------------------- importing and undoing


def test_import_then_the_same_file_again_saves_nothing_new(client):
    data = _example("example_hatchery_log.csv")
    first = _upload(client, "import", data, name="November log.csv").json()
    assert first["rows_saved"] == 7 and first["rows_skipped"] == 1 and first["import_id"] is not None
    saved = _readings()
    assert len(saved) == 7
    assert {r.source for r in saved} == {"csv"} and all(r.is_example is False for r in saved)
    assert saved[0].created_by == "Dana Ortiz"

    again = _upload(client, "import", data, name="November log (1).csv").json()
    assert again["rows_saved"] == 0 and again["duplicates"] == 7 and again["import_id"] is None
    assert len(_readings()) == 7

    imports = client.get("/api/water/imports").json()["imports"]
    assert len(imports) == 1
    assert imports[0] | {"imported_at": None, "when_text": None} == {
        "id": first["import_id"], "filename": "November log.csv", "imported_at": None, "when_text": None,
        "imported_by": "Dana Ortiz", "rows_read": 8, "rows_saved": 7, "rows_skipped": 1,
    }


def test_a_repeated_row_inside_one_file_is_saved_once(client):
    data = b"Date,Time,Tank,pH\n11/20/26,8:00 AM,T-01,7.9\n11/20/26,08:00,T-01,7.90\n11/20/26,8:00 AM,T-01,7.8\n"
    result = _upload(client, "import", data).json()
    assert result["rows_saved"] == 2 and result["duplicates"] == 1


def test_undo_an_import(client):
    first = _upload(client, "import", _example("example_hatchery_log.csv")).json()
    _upload(client, "import", _example("example_intake_log_fahrenheit.csv"), line_id="L2")
    assert len(_readings()) == 10

    assert client.delete(f"/api/water/imports/{first['import_id']}").status_code == 204
    assert len(_readings()) == 3
    assert [i["filename"] for i in client.get("/api/water/imports").json()["imports"]] == ["log.csv"]
    assert client.delete(f"/api/water/imports/{first['import_id']}").status_code == 404

    # Undone, the file imports again
    assert _upload(client, "import", _example("example_hatchery_log.csv")).json()["rows_saved"] == 7


def test_a_line_or_tank_with_readings_cant_be_deleted(client):
    assert client.post("/api/setup/lines", json={"id": "L3", "name": "Line 3"}).status_code == 201
    assert client.post("/api/water/readings", json={"line_id": "L3", "ph": 7.9}).status_code == 201
    refused = client.delete("/api/setup/lines/L3")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "This line has water readings in its history, so it can't be deleted."


# ---------------------------------------------------------------- one reading at a time


def test_manual_entry(client):
    when = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=5)
    body = {"tank_id": "T-03", "measured_at": when.isoformat(), "temp_c": 25.4, "ph": 7.91, "extra": {"Ammonia mg/L": 0.05}}
    response = client.post("/api/water/readings", json=body)
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["duplicate"] is False and saved["source"] == "manual" and saved["place_text"] == "T-03"
    assert saved["ph"] == 7.91 and saved["extra"] == {"ammonia_mgl": 0.05}

    assert client.post("/api/water/readings", json=body).json()["duplicate"] is True
    assert len(_readings()) == 1

    for bad, message in (
        ({"tank_id": "T-03", "line_id": "L1", "ph": 7.9}, "Give a tank or a line, not both."),
        ({"ph": 7.9}, "Give a tank or a line, not both."),
        ({"tank_id": "T-99", "ph": 7.9}, "No tank called T-99."),
        ({"line_id": "L1"}, "Enter at least one reading."),
        ({"line_id": "L1", "ph": 5.2}, "pH 5.2 is outside 6.5 to 9.5."),
        ({"line_id": "L1", "ph": 7.9, "measured_at": (datetime.now() + timedelta(days=1)).isoformat()},
         "Measured at can't be in the future."),
    ):
        refused = client.post("/api/water/readings", json=bad)
        assert refused.status_code == 422 and refused.json()["detail"] == message, bad
    assert client.post("/api/water/readings", json={"line_id": "L1", "ph": 15}).status_code == 422

    # A tank's list includes what was read on its line
    client.post("/api/water/readings", json={"line_id": "L1", "omega_arag": 2.7})
    client.post("/api/water/readings", json={"line_id": "L2", "omega_arag": 1.5})
    listed = client.get("/api/water/readings", params={"tank_id": "T-03"}).json()["readings"]
    assert [(r["tank_id"], r["line_id"]) for r in listed] == [(None, "L1"), ("T-03", None)]
    assert len(client.get("/api/water/readings", params={"line_id": "L2"}).json()["readings"]) == 1
    since = client.get("/api/water/readings", params={"since": (when + timedelta(minutes=1)).isoformat()}).json()
    assert len(since["readings"]) == 2


# ---------------------------------------------------------------- readings in the rules


def _line(client: TestClient, line_id: str) -> dict:
    return next(x for x in client.get("/api/floor").json()["lines"] if x["id"] == line_id)


def _signal_keys(client: TestClient, tank_id: str) -> set[str]:
    return {s["key"] for s in client.get(f"/api/tanks/{tank_id}").json()["signals"]}


def test_a_line_reading_shows_on_the_line_and_counts_for_every_tank_on_it(client):
    assert _line(client, "L1")["omega"] == pytest.approx(2.9)
    assert _signal_keys(client, "T-01") == set()
    t01_check = client.get("/api/tanks/T-01").json()["latest_check"]["id"]

    response = client.post("/api/water/readings", json={"line_id": "L1", "omega_arag": 1.3, "ph": 7.6})
    assert response.status_code == 201

    line1 = _line(client, "L1")
    assert line1["omega"] == pytest.approx(1.3) and line1["ph"] == pytest.approx(7.6)
    assert line1["water"]["at"] == response.json()["measured_at"]
    assert line1["alert"] is True  # every running tank on line 1 now reads corrosive water

    tank = client.get("/api/tanks/T-01").json()
    assert {"omega", "ph"} <= {s["key"] for s in tank["signals"]}
    assert tank["level"] == "watch"  # water alone never goes above Watch
    assert tank["line_water"]["omega_arag"] == pytest.approx(1.3)
    assert {"omega", "ph"} <= _signal_keys(client, "T-07")

    with Session(db.get_engine()) as session:
        assert water_by_scope(load_world(session))["L1"].omega_arag == pytest.approx(1.3)

    # The check saved before the reading keeps what was said when it was saved
    snapshot = client.get(f"/api/checks/{t01_check}").json()["snapshot"]
    assert snapshot["level"] == "ok" and not {"omega", "ph"} & {row["key"] for row in snapshot["condition"]}


def test_a_tank_reading_counts_only_for_that_tank(client):
    assert client.post("/api/water/readings", json={"tank_id": "T-07", "omega_arag": 1.2}).status_code == 201
    assert "omega" in _signal_keys(client, "T-07")
    assert "omega" not in _signal_keys(client, "T-01")
    assert _line(client, "L1")["omega"] == pytest.approx(1.2)  # the line card shows the newest reading on the line


def test_an_imported_log_counts_once_saved_and_stops_counting_when_undone(client):
    now = datetime.now().replace(second=0, microsecond=0)
    earlier = now - timedelta(minutes=30)
    data = (
        "# EXAMPLE DATA\nDate,Time,Intake,Omega,pH\n"
        f"{earlier:%m/%d/%y},{earlier:%I:%M %p},Line 1,1.4,7.62\n"
        f"{now:%Y-%m-%d},{now:%H:%M},1,1.3,7.60\n"
    ).encode()
    imported = _upload(client, "import", data).json()
    assert imported["rows_saved"] == 2
    assert _line(client, "L1")["omega"] == pytest.approx(1.3)
    assert "omega" in _signal_keys(client, "T-08")

    client.delete(f"/api/water/imports/{imported['import_id']}")
    assert _line(client, "L1")["omega"] == pytest.approx(2.9)
    assert "omega" not in _signal_keys(client, "T-08")


def test_a_check_saved_after_a_log_reading_stores_it_in_its_snapshot(client):
    client.post("/api/water/readings", json={"line_id": "L1", "omega_arag": 1.3, "ph": 7.6,
                                             "measured_at": (datetime.now() - timedelta(hours=1)).isoformat()})
    saved = client.post("/api/checks", json={"tank_id": "T-01", "live_est": 3_000_000}).json()
    detail = client.get(f"/api/checks/{saved['check_id']}").json()
    assert detail["snapshot"]["level"] == "watch"
    assert {row["key"] for row in detail["snapshot"]["condition"]} >= {"omega", "ph"}
    assert detail["water"]["omega_arag"] is None  # the check's own record still says what was typed into it


# ---------------------------------------------------------------- the pure merge


T0 = datetime(2026, 11, 20, 8, 0)
WINDOW = timedelta(hours=24)


def test_newest_values_fill_gaps_only_from_close_readings():
    readings = [
        Reading(T0 - timedelta(hours=30), {"ph": 7.9, "omega_arag": 2.9}),
        Reading(T0 - timedelta(hours=2), {"ph": 7.7}),
        Reading(T0, {"temp_c": 25.0}),
    ]
    values, newest = newest_values(readings, ("temp_c", "ph", "omega_arag"), WINDOW)
    assert newest == T0 and values == {"temp_c": 25.0, "ph": 7.7, "omega_arag": None}


def test_topped_up_takes_the_newer_value_and_fills_gaps_from_the_window():
    check = CheckData(sampled_at=T0, ph=7.9, omega_arag=None, temp_c=25.0)
    log = [
        Reading(T0 - timedelta(hours=30), {"omega_arag": 3.1}),  # too old to fill the gap
        Reading(T0 - timedelta(hours=3), {"ph": 7.5}),  # older than the check's own pH
        Reading(T0 + timedelta(hours=2), {"temp_c": 26.5}),
    ]
    assert topped_up(check, log, WINDOW, until=T0) == check
    later = topped_up(check, log, WINDOW, until=T0 + timedelta(hours=5))
    assert (later.ph, later.omega_arag, later.temp_c) == (7.9, None, 26.5)
    log.insert(1, Reading(T0 - timedelta(hours=20), {"omega_arag": 1.6}))
    assert topped_up(check, log, WINDOW, until=T0).omega_arag == 1.6
    # The check wins a tie with the log
    assert topped_up(check, [Reading(T0, {"ph": 7.1})], WINDOW, until=T0).ph == 7.9


# ---------------------------------------------------------------- access gate


def test_the_access_gate_covers_the_water_log(client, monkeypatch):
    monkeypatch.setenv("THETIS_ACCESS_CODE", "tide-pool-0042")
    data = _example("example_hatchery_log.csv")
    for response in (
        _upload(client, "preview", data),
        _upload(client, "import", data),
        client.post("/api/water/readings", json={"line_id": "L1", "ph": 7.9}),
        client.get("/api/water/readings"),
        client.get("/api/water/imports"),
        client.delete("/api/water/imports/1"),
    ):
        assert response.status_code == 401
        assert response.json() == {"detail": "Sign in with the access code."}
    monkeypatch.delenv("THETIS_ACCESS_CODE")
    assert _readings() == []
