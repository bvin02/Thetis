"""The water log: CSV import with a preview, manual readings, undo, and readings counting in the rules."""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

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
from tests.xlsx import Time, workbook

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


# ---------------------------------------------------------------- messy files


def _column(result: dict, header: str) -> dict:
    return next(c for c in result["columns"] if c["header"] == header)


def test_a_wide_log_typed_up_from_paper(client):
    """Windows-1252, semicolons, titles over a two-row header and a units row, day-first dates, clutter in the cells."""
    response = _upload(client, "preview", _example("example_wide_log_dayfirst.csv"))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["source"] == {"kind": "csv", "sheet": None, "sheets": [], "delimiter": "semicolons",
                                "encoding": "Windows-1252", "header_rows": [5, 6], "units_row": 7}
    assert (result["date_order"], result["date_order_how"]) == ("dmy", "detected")
    assert "13/11/2026" in result["date_order_note"]
    assert result["notes"][0] == "Rows 2 to 3, above the header, were read as a title or notes and not imported."

    # One column per place and parameter, its unit from the units row
    assert _column(result, "T1 Temp (°C)")["label"] == "Temperature °C at T-01"
    assert _column(result, "T3 pH (NBS)")["label"] == "pH at T-03"
    assert _column(result, "L2 Sal (ppt)") | {"note": None} == {
        "header": "L2 Sal (ppt)", "field": "salinity_ppt", "label": "Salinity ppt at Line 2", "note": None}
    assert _column(result, "L2 Sal (ppt)")["note"] == "Decimal commas read as points."

    # Three sheet rows, one reading per place in each
    assert result["rows_read"] == 4 and result["rows_ready"] == 9 and result["rows_skipped"] == 1
    first = [(r["place_text"], r["measured_at"], r["temp_c"], r["ph"], r["salinity_ppt"]) for r in result["rows"][:3]]
    assert first == [("T-01", "2026-11-13T08:00:00", 25.1, 7.98, None), ("T-03", "2026-11-13T08:00:00", 25.3, 7.9, None),
                     ("Line 2", "2026-11-13T08:00:00", 24.8, None, 29.5)]
    messages = {(p["row"], p["column"]): (p["kind"], p["message"]) for p in result["problems"]}
    assert messages[(8, "T3 pH (NBS)")] == ("note", "'~7,9' was saved as 7.9; the sheet marked it as approximate.")
    assert messages[(9, "L2 Sal (ppt)")] == ("note", "'>35' was saved as 35, the limit it gave; the real value was higher.")
    assert messages[(10, "T3 Temp (°C)")] == ("left_out", "'broken' isn't a number, so it was left out.")
    assert messages[(12, None)] == ("skipped", "No readings in this row.")

    saved = _upload(client, "import", _example("example_wide_log_dayfirst.csv")).json()
    assert saved["rows_saved"] == 9
    assert {(r.tank_id, r.line_id) for r in _readings()} == {("T-01", None), ("T-03", None), (None, "L2")}


def test_am_and_pm_columns_with_no_year_on_the_dates(client):
    data = _example("example_am_pm_log_tabs.csv")
    result = _upload(client, "preview", data, line_id="L2").json()
    assert result["source"]["delimiter"] == "tabs" and result["source"]["encoding"] == "UTF-8"
    assert _column(result, "Temp PM")["label"] == "Temperature °C (PM)"
    assert "AM and PM columns are saved at 08:00 and 16:00 on their date." in result["notes"]
    assert [(r["measured_at"], r["temp_c"], r["ph"]) for r in result["rows"]] == [
        ("2026-11-01T08:00:00", 25.1, 7.92), ("2026-11-01T16:00:00", 25.6, 7.88), ("2026-11-02T08:00:00", 25.0, 7.9),
        ("2026-11-03T08:00:00", 24.9, 7.94), ("2026-11-03T16:00:00", 25.4, 7.91),
    ]
    assert result["rows"][0]["do_mgl"] == 7.1 and result["rows"][1]["do_mgl"] is None
    assert _problem(result, 6) == [{"row": 6, "column": "Sal AM", "kind": "note",
                                    "message": "'<5' was saved as 5, the limit it gave; the real value was lower."}]

    # Without the title there's no season year, so dates without one are skipped, with the reason
    untitled = data.replace(b"Intake log 2026\n", b"")
    skipped = _upload(client, "preview", untitled, line_id="L2").json()
    assert skipped["rows_ready"] == 0 and skipped["rows_skipped"] == 3
    assert "'Nov 1' has no year" in _problem(skipped, 3)[0]["message"]
    # A file name with the year is enough
    assert _upload(client, "preview", untitled, name="intake 2026.csv", line_id="L2").json()["rows_ready"] == 5


def test_ambiguous_dates_are_read_month_first_unless_flipped(client):
    data = b"Date,Tank,pH\n03/04/2026,T-01,7.9\n05/06/2026,T-01,7.8\n"
    result = _upload(client, "preview", data).json()
    assert (result["date_order"], result["date_order_how"]) == ("mdy", "assumed")
    assert "Choose day first if that's wrong." in result["date_order_note"]
    assert [r["measured_at"][:10] for r in result["rows"]] == ["2026-03-04", "2026-05-06"]
    flipped = _upload(client, "preview", data, date_order="dmy").json()
    assert [r["measured_at"][:10] for r in flipped["rows"]] == ["2026-04-03", "2026-06-05"]
    assert flipped["date_order_how"] == "chosen"
    assert _upload(client, "import", data, date_order="dmy").json()["rows_saved"] == 2
    assert [r.measured_at.date() for r in _readings()] == [date(2026, 4, 3), date(2026, 6, 5)]
    assert _upload(client, "preview", data, date_order="dym").status_code == 422


def test_a_unit_in_a_cell_that_contradicts_the_header_is_left_out(client):
    data = "Date,Tank,Temp (°C),NH3 (mg/L)\n11/20/26,T-01,77 F,<0.1\n11/20/26,T-02,25.1 °C,0.02\n".encode()
    result = _upload(client, "preview", data).json()
    assert _problem(result, 2)[0] | {"message": ""} == {"row": 2, "column": "Temp (°C)", "kind": "left_out", "message": ""}
    assert "'77 F' is in °F but the column is in °C" in _problem(result, 2)[0]["message"]
    assert result["rows"][0]["extra"] == {"nh3_mgl": 0.1}  # the bound, with a note on the row
    assert _problem(result, 2)[1]["kind"] == "note" and result["rows"][1]["temp_c"] == 25.1


def test_a_log_of_other_numbers_only_still_has_a_header(client):
    result = _upload(client, "preview", b"Date,Tank,NH3 (mg/L)\n11/20/26,T-01,0.02\n").json()
    assert result["rows"][0]["extra"] == {"nh3_mgl": 0.02}


def test_a_wide_column_for_a_tank_not_set_up_is_ignored_with_the_reason(client):
    data = b"Date,T1 pH,T99 pH,Sal\n11/20/26,7.9,7.8,29\n"
    result = _upload(client, "preview", data).json()
    assert _column(result, "T99 pH")["note"] == "No tank or line called 'T99'. Add it in Setup, then import again."
    # A shared column says no place of its own in a file with no Tank column
    assert _column(result, "Sal")["field"] is None and "Doesn't say which tank or line" in _column(result, "Sal")["note"]
    assert [(r["tank_id"], r["ph"]) for r in result["rows"]] == [("T-01", 7.9)]
    # Picking where the file's readings were taken puts the shared column there
    placed = _upload(client, "preview", data, line_id="L1").json()
    assert [(r["tank_id"], r["line_id"], r["ph"], r["salinity_ppt"]) for r in placed["rows"]] == [
        ("T-01", None, 7.9, None), (None, "L1", None, 29.0)]


def _xlsx_upload(client: TestClient, path: str, data: bytes, **form):
    return client.post(f"/api/water/{path}", data=form, files={
        "file": ("log.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


def test_an_excel_workbook(client):
    data = workbook({
        "Cover": [],
        "Log": [["Hatchery water log 2026"], [], ["Date", "Time", "Tank", "Temp (C)", "pH", "Checked by"],
                [date(2026, 11, 20), Time(7, 45), "T-01", 25.3, 7.98, "DO"],
                [datetime(2026, 11, 20, 14, 30), None, "t3", 25.1, "7,9", True]],
        "Line log": [["Date", "Line", "Omega"], [date(2026, 11, 21), "L1", 2.9]],
    })
    result = _xlsx_upload(client, "preview", data).json()
    assert result["source"] | {"header_rows": None} == {
        "kind": "xlsx", "sheet": "Log", "sheets": ["Cover", "Log", "Line log"], "delimiter": None, "encoding": None,
        "header_rows": None, "units_row": None}
    assert result["source"]["header_rows"] == [3]
    assert [(r["tank_id"], r["measured_at"], r["temp_c"], r["ph"]) for r in result["rows"]] == [
        ("T-01", "2026-11-20T07:45:00", 25.3, 7.98), ("T-03", "2026-11-20T14:30:00", 25.1, 7.9)]

    other = _xlsx_upload(client, "preview", data, sheet="Line log").json()
    assert other["source"]["sheet"] == "Line log" and other["rows"][0]["omega_arag"] == 2.9
    assert _xlsx_upload(client, "import", data, sheet="Line log").json()["rows_saved"] == 1
    missing = _xlsx_upload(client, "preview", data, sheet="Nope")
    assert missing.status_code == 422 and "The sheets are: Cover, Log, Line log." in missing.json()["detail"]
    assert "is empty" in _xlsx_upload(client, "preview", data, sheet="Cover").json()["detail"]


def test_an_old_excel_file_is_refused_with_what_to_do(client):
    response = client.post("/api/water/preview", files={"file": ("log.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(64),
                                                                  "application/vnd.ms-excel")})
    assert response.status_code == 422
    assert response.json()["detail"] == ("That's an old Excel file (.xls). In Excel, choose Save As and save it as .xlsx "
                                         "or CSV, then import that.")


def test_an_excel_file_over_the_size_limit_is_refused(client, monkeypatch):
    monkeypatch.setattr(config, "WATER_LOG_MAX_BYTES", 100)
    data = workbook({"Log": [["Date", "Tank", "pH"], [date(2026, 11, 20), "T-01", 7.9]]})
    assert _xlsx_upload(client, "preview", data).status_code == 413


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


# ---------------------------------------------------------------- logger and data-archive files
# Shaped like the public files hatchery intake water is published in: ERDDAP CSVs (a "time" column in UTC, a row of
# UDUNITS under the header, NaN or -9999 for no reading, QARTOD flag columns) and BCO-DMO CSVs (year, month and day
# in their own columns, times as HHMM with decimal minutes, "nd" for no data). The values are made up.

ERDDAP_LOG = b"""time,latitude,longitude,z,omega_aragonite,sea_water_practical_salinity,total_alkalinity_ta,\
sea_water_temperature,pco2,sea_water_ph_reported_on_total_scale
UTC,degrees_north,degrees_east,m,1,1e-3,,degree_Celsius,microatm,1
2018-07-01T00:20:00Z,60.0992,-149.4428,0.0,1.52,29.8,2010.5,12.1,412.3,8.02
2018-07-01T01:20:00Z,60.0992,-149.4428,0.0,NaN,NaN,NaN,11.9,NaN,NaN
2018-07-01T02:20:00Z,60.0992,-149.4428,0.0,-9999,29.6,-9999,11.8,-9999,-9999
"""


@pytest.mark.parametrize(("header", "expected"), [
    ("sea_water_ph_reported_on_total_scale", "ph"), ("pHT", "ph"), ("pH_tot", "ph"), ("pH mV", None),
    ("Omega Arg", "omega_arag"), ("Omega Cal", None), ("Temp std dev (±)", None), ("Sal SD", None),
    ("AT (µmol/kg)", "alkalinity_umol_kg"), ("sea_water_practical_salinity", "salinity_ppt"),
    ("time (UTC)", "time"), ("Date Time (GMT)", "datetime"), ("year", "year"), ("month", "month"),
    ("julian_day", "doy"), ("latitude (degrees_north)", "position"), ("station_id", "position"),
    ("sea_water_temperature_qc_agg", "qc"), ("pH flag", "qc"),
])
def test_archive_header_variants(header, expected):
    assert field_for(header)[0] == expected


def test_an_erddap_csv_with_a_units_row_utc_times_and_missing_codes(client):
    result = _upload(client, "preview", ERDDAP_LOG, line_id="L1").json()
    assert result["source"]["units_row"] == 2
    fields = {c["header"]: c["field"] for c in result["columns"]}
    assert fields["time (UTC)"] == "datetime"
    assert fields["latitude (degrees_north)"] is None and fields["longitude (degrees_east)"] is None
    assert fields["sea_water_ph_reported_on_total_scale"] == "ph"
    assert fields["pco2 (microatm)"] == "extra"
    assert result["rows_ready"] == 3 and result["rows_skipped"] == 0 and result["cells_left_out"] == 0
    first, _, last = result["rows"]
    local = datetime(2018, 7, 1, 0, 20, tzinfo=UTC).astimezone().replace(tzinfo=None)  # the app keeps local times
    assert first["measured_at"] == local.isoformat()
    assert (first["ph"], first["omega_arag"], first["extra"]["pco2_microatm"]) == (8.02, 1.52, 412.3)
    # -9999 is no reading: never a pH out of range, and never saved as a pCO2 of -9999
    assert last["ph"] is None and last["omega_arag"] is None and "pco2_microatm" not in last["extra"]
    assert last["salinity_ppt"] == 29.6
    assert "4 cells held a missing-value code such as -999 or -9999, read as no reading." in result["notes"]

    saved = _upload(client, "import", ERDDAP_LOG, line_id="L1").json()
    assert saved["rows_saved"] == 3
    assert all(-9999 not in (r.extra or {}).values() for r in _readings() if r.line_id == "L1")


def test_utc_times_with_no_offset_are_saved_in_local_time(client, monkeypatch):
    import time as clock

    monkeypatch.setenv("TZ", "America/Los_Angeles")
    clock.tzset()
    try:
        data = b"Date Time (UTC),Temp (C)\n2018-07-01 12:00,12.1\n2018-07-01T12:00:00Z,12.2\n2018-07-01,12.3\n"
        result = _upload(client, "preview", data, line_id="L1").json()
    finally:
        monkeypatch.delenv("TZ")
        clock.tzset()
    # 12:00 UTC is 05:00 in Seattle in July, whether the header or the cell says UTC; a date with no time isn't moved
    assert [r["measured_at"] for r in result["rows"]] == [
        "2018-07-01T05:00:00", "2018-07-01T05:00:00", "2018-07-01T00:00:00"]
    assert any(n.startswith("Times are in UTC, as the header says") for n in result["notes"])


def test_a_bco_dmo_file_with_year_month_and_day_columns(client):
    data = b"""julian_day,month,day,year,time,temp,sal,pH_tot,omega_A
129.0035,5,9,2009,0005.0,12.31,33.12,7.89,1.62
129.5104,5,9,2009,1215.5,nd,nd,7.95,1.81
129.6,5,32,2009,1424.0,13.1,32.9,7.96,1.83
"""
    result = _upload(client, "preview", data, line_id="L1").json()
    fields = {c["header"]: (c["field"], c["note"]) for c in result["columns"]}
    assert fields["day"][0] == "day" and fields["month"][0] == "month" and fields["year"][0] == "year"
    assert fields["julian_day"] == (None, "Not needed: the year, month and day columns give the date.")
    assert "Dates are put together from the year, month and day columns." in result["notes"]
    assert [(r["measured_at"], r["temp_c"], r["ph"]) for r in result["rows"]] == [
        ("2009-05-09T00:05:00", 12.31, 7.89), ("2009-05-09T12:15:30", None, 7.95)]
    assert _problem(result, 4)[0]["message"] == "Couldn't read the date from year '2009', month '5' and day '32'."


def test_a_day_of_year_column_gives_the_date_and_its_fraction_the_time(client):
    data = b"year,doy,temp,sal\n2009,129.0035,12.31,33.12\n2009,129.5,13.05,32.95\n2009,400,13,33\n"
    result = _upload(client, "preview", data, line_id="L1").json()
    assert [r["measured_at"] for r in result["rows"]] == ["2009-05-09T00:05:02", "2009-05-09T12:00:00"]
    assert not any("There's no time column" in n for n in result["notes"])
    assert _problem(result, 4)[0]["kind"] == "skipped"


def test_a_lone_year_or_month_column_beside_a_date_is_ignored_not_saved(client):
    data = b"Date,Year,Month,Temp\n2026-11-20,2026,11,25.1\n"
    result = _upload(client, "preview", data, line_id="L1").json()
    assert result["rows"][0]["extra"] == {} and result["rows"][0]["measured_at"] == "2026-11-20T00:00:00"
    assert {c["header"]: c["field"] for c in result["columns"]}["Year"] is None


def test_quality_flag_columns_leave_out_failed_values(client):
    data = b"""time,sea_water_temperature,sea_water_temperature_qc_agg,pH,pH_qc,pco2,pco2_flag,sal,sal_flag
UTC,degree_Celsius,1,1,1,microatm,1,1e-3,1
2018-07-01T00:20:00Z,12.1,1,8.02,1,412.3,1,29.8,0
2018-07-01T01:20:00Z,12.0,3,8.01,4,425.0,1,29.7,1
2018-07-01T02:20:00Z,35.0,4,7.99,2,NaN,9,29.6,1
"""
    result = _upload(client, "preview", data, line_id="L1").json()
    columns = {c["header"]: c for c in result["columns"]}
    assert columns["pH_qc"]["label"] == "Quality flags for pH"
    # 0 isn't a QARTOD or WOCE flag, so that column's flags aren't trusted either way
    assert columns["sal_flag"]["field"] is None and "weren't used" in columns["sal_flag"]["note"]
    rows = result["rows"]
    assert [r["temp_c"] for r in rows] == [12.1, 12.0, None]
    assert [r["ph"] for r in rows] == [8.02, None, 7.99]
    assert [r["salinity_ppt"] for r in rows] == [29.8, 29.7, 29.6]
    assert _problem(result, 4)[0]["message"] == "'8.01' is flagged 4 (failed) in pH_qc, so it was left out."
    assert "1 value the file flags 3 (suspect) was kept." in result["notes"]
    assert result["cells_left_out"] == 2


def test_a_long_logger_file_previews_quickly_and_the_preview_stays_small(client):
    import time as clock

    lines = [b"time,sea_water_temperature,sea_water_practical_salinity,sea_water_ph_reported_on_total_scale",
             b"UTC,degree_Celsius,1e-3,1"]
    start = datetime(2018, 7, 1)
    for i in range(config.WATER_LOG_MAX_ROWS):
        at = start + timedelta(minutes=10 * i)
        lines.append(f"{at:%Y-%m-%dT%H:%M:%SZ},{11 + i % 7 / 10},{29.5 + i % 5 / 10},{7.9 + i % 3 / 100:.2f}".encode())
    began = clock.perf_counter()
    result = _upload(client, "preview", b"\n".join(lines), line_id="L1").json()
    assert clock.perf_counter() - began < 20
    assert result["rows_ready"] == config.WATER_LOG_MAX_ROWS
    assert len(result["rows"]) == config.WATER_LOG_PREVIEW_ROWS
