"""Run records: past-season import, the good-versus-bad comparison, water during a run, and pathogen wording."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, db, models
from app.main import app
from app.rules import compare
from app.rules.actions import actions_for
from app.rules.advisor import why_for
from app.rules.assess import assess
from app.rules.series import BatchData, CheckData
from app.rules.text import TankBrief, chip_for, summary_for, title_for
from app.seed import run_seed
from app.services.run_import import crash_day_in, parse_count, read_result, run_field_for
from tests.xlsx import workbook

EXAMPLE = config.FIXTURES_DIR / "runs" / "example_past_season.csv"
MESSY = config.FIXTURES_DIR / "runs" / "example_runs_dayfirst_semicolon.csv"


@pytest.fixture()
def client():
    run_seed(full=False, reset=True)
    with TestClient(app) as test_client:
        yield test_client


def _upload(client: TestClient, path: str, data: bytes, name: str = "runs.csv", **form):
    return client.post(f"/api/runs/{path}", files={"file": (name, data, "text/csv")}, data=form)


def _imported() -> list[models.Batch]:
    with Session(db.get_engine()) as session:
        return list(session.exec(select(models.Batch).where(models.Batch.import_id.is_not(None)).order_by(models.Batch.code)))


def _factor(result: dict, key: str) -> dict:
    return next(f for f in result["factors"] if f["key"] == key)


# ---------------------------------------------------------------- reading a sheet


@pytest.mark.parametrize(("header", "expected"), [
    ("Run ID", "code"), ("Batch", "code"), ("Lot #", "code"), ("Tank", "tank"), ("Tank no", "tank"),
    ("Spawn date", "spawn_date"), ("Spawned", "spawn_date"), ("Date spawned", "spawn_date"),
    ("End date", "end_date"), ("Closed", "end_date"), ("Dumped on", "end_date"), ("Set date", "end_date"),
    ("Broodstock", "broodstock"), ("Brood source", "broodstock"), ("Origin", "broodstock"),
    ("Stocked", "stocked"), ("Eggs", "stocked"), ("Larvae stocked", "stocked"), ("Eggs stocked", "stocked"),
    ("Set", "set_count"), ("Set count", "set_count"), ("Eyed", "set_count"),
    ("Outcome", "result"), ("Result", "result"), ("Status", "result"),
    ("Crash day", "crash_day"), ("Day crashed", "crash_day"), ("Algae", "algae"), ("Feed", "algae"),
    ("Notes", "note"), ("Avg temp (C)", None), ("Min pH", None), ("Spawn count", None),
    ("Spawn", "spawn_date"), ("Fert date", "spawn_date"), ("Fertilized", "spawn_date"),
])
def test_header_variants(header, expected):
    assert run_field_for(header) == expected


@pytest.mark.parametrize(("word", "result", "outcome"), [
    ("good", "good", None), ("OK", "good", None), ("set well", "good", "moved_to_setting"), ("Harvested", "good", "harvested"),
    ("poor", "poor", None), ("slow", "poor", None), ("Poor - slow growth", "poor", None), ("low set", "poor", None),
    ("crash", "crashed", "crashed"), ("Crashed d9", "crashed", "crashed"), ("dumped", "crashed", "discarded"),
    ("discarded", "crashed", "discarded"), ("failed", "crashed", None), ("crahsed", "crashed", "crashed"),
    ("D/C", "crashed", "discarded"), ("dumped day 9", "crashed", "discarded"), ("crash d7", "crashed", "crashed"),
    ("set ok", "good", "moved_to_setting"), ("poor set", "poor", None), ("good", "good", None), ("fine", "good", None),
    ("dead", "crashed", "crashed"), ("All dead", "crashed", "crashed"),
])
def test_outcome_words(word, result, outcome):
    read = read_result(word)
    assert read is not None and read[:2] == (result, outcome)


@pytest.mark.parametrize(("text", "count"), [
    ("12M", 12_000_000), ("12 mil", 12_000_000), ("12 million", 12_000_000), ("1.2e7", 12_000_000),
    ("12,000,000", 12_000_000), ("12.000.000", 12_000_000), ("12MM", 12_000_000), ("850k", 850_000),
    ("~1.2M", 1_200_000), ("1,200", 1_200), ("n/a", None),
])
def test_counts_as_sheets_write_them(text, count):
    assert parse_count(text) == count


def test_crash_day_in_an_outcome():
    assert [crash_day_in(t) for t in ("dumped day 9", "crash d7", "crashed D12", "died 5 days in", "crashed", "D/C")] == [
        9, 7, 12, 5, None, None]


def test_unreadable_outcome_and_counts():
    assert read_result("not good") is None and read_result("no set") is None
    assert read_result("see notebook") is None
    assert parse_count("1,200,000") == 1_200_000 and parse_count("1.5M") == 1_500_000 and parse_count("900k") == 900_000
    assert parse_count("—") is None
    with pytest.raises(ValueError):
        parse_count("lots")


def test_preview_of_the_example_season_saves_nothing(client):
    preview = _upload(client, "preview", EXAMPLE.read_bytes())
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["rows_read"] == 30 and body["rows_ready"] == 30 and body["rows_skipped"] == 0  # the blank row isn't read
    assert body["tanks_to_create"] == ["T-11", "T-12"]  # the spelling the sheet uses most
    fields = {c["header"]: c["field"] for c in body["columns"]}
    assert fields["Avg temp (C)"] == "extra" and fields["Min pH"] == "extra" and fields["Brood source"] == "broodstock"
    typo = [p for p in body["problems"] if "crahsed" in p["message"]]
    assert typo and typo[0]["kind"] == "note"
    assert body["rows"][0]["tank_id"] == "T-01" and body["rows"][0]["new_tank"] is False  # "T1" is T-01
    assert _imported() == []


def test_import_saves_closed_runs_with_their_record(client):
    result = _upload(client, "import", EXAMPLE.read_bytes(), name="season.csv").json()
    assert result["rows_saved"] == 30 and result["import_id"]
    runs = {b.code: b for b in _imported()}
    assert len(runs) == 30 and all(b.status == "closed" for b in runs.values())
    first = runs["S26-01"]
    assert (first.tank_id, first.spawn_date, first.result, first.stocked) == ("T-01", date(2026, 3, 4), "poor", 1_500_000)
    assert first.broodstock_source == "Willapa wild" and first.set_count == 48_000 and first.closed_on == date(2026, 3, 26)
    assert first.extra == {"avg_temp_c": 25.5, "min_ph": 7.86}
    dumped = runs["S26-11"]  # crashed with no end date: it ends on its crash day
    assert dumped.result == "crashed" and dumped.outcome == "discarded" and dumped.closed_on == date(2026, 5, 9)
    with Session(db.get_engine()) as session:
        assert session.get(models.Tank, "T-11").geom is None  # a plain tank, off the floor plan
        feeds = session.exec(select(models.AlgaeFeed).where(models.AlgaeFeed.batch_id == first.id)).all()
        assert [f.species_or_strain for f in feeds] == ["Iso + Chaet"]
    listed = client.get("/api/runs").json()["runs"]
    assert {r["code"] for r in listed} >= set(runs) and any(r["status"] == "active" for r in listed)


def test_tanks_can_be_left_out_instead_of_created(client):
    preview = _upload(client, "preview", EXAMPLE.read_bytes(), create_tanks="false").json()
    assert preview["tanks_to_create"] == [] and preview["rows_ready"] == 20 and preview["rows_skipped"] == 10
    assert any("No tank called 'T11'" in p["message"] for p in preview["problems"])
    _upload(client, "import", EXAMPLE.read_bytes(), create_tanks="false")
    with Session(db.get_engine()) as session:
        assert session.get(models.Tank, "T-11") is None


def test_importing_the_same_sheet_twice_saves_nothing_new(client):
    first = _upload(client, "import", EXAMPLE.read_bytes()).json()
    again = _upload(client, "preview", EXAMPLE.read_bytes()).json()
    assert again["rows_ready"] == 0 and again["duplicates"] == 30 and again["tanks_to_create"] == []
    second = _upload(client, "import", EXAMPLE.read_bytes()).json()
    assert second["import_id"] is None and second["rows_saved"] == 0
    assert len(_imported()) == 30 and len(client.get("/api/runs/imports").json()["imports"]) == 1
    assert first["import_id"]


def test_undo_removes_the_runs_and_the_tanks_it_made(client):
    import_id = _upload(client, "import", EXAMPLE.read_bytes()).json()["import_id"]
    run_id = _imported()[0].id
    assert client.post(f"/api/runs/{run_id}/labs", json={"sampled_on": "2026-03-10", "test": "TCBS plate",
                                                         "result": "low"}).status_code == 201
    assert client.delete(f"/api/runs/imports/{import_id}").status_code == 204
    assert _imported() == []
    with Session(db.get_engine()) as session:
        assert session.get(models.Tank, "T-11") is None and session.get(models.Tank, "T-01") is not None
        assert session.exec(select(models.LabResult)).all() == [] and session.exec(select(models.AlgaeFeed)).all() == []
    assert client.delete(f"/api/runs/imports/{import_id}").status_code == 404


def test_rows_it_cant_read_say_why(client):
    sheet = (
        "Batch,Tank,Spawn date,Outcome,End date,Stocked\n"
        "A1,T-01,3/2/2026,good,3/1/2026,lots\n"  # end before spawn, and a count that isn't one
        "A2,T-02,,good,,\n"
        "A3,T-02,3/9/2026,see notebook,,\n"
        "A4,,3/9/2026,good,,\n"
        f"A5,T-02,{(date.today() + timedelta(days=3)).isoformat()},good,,\n"
    ).encode()
    body = _upload(client, "preview", sheet).json()
    messages = {(p["row"], p["kind"]): p["message"] for p in body["problems"]}
    assert any("before the spawn date" in p["message"] for p in body["problems"] if p["row"] == 2)
    assert "'lots' isn't a number" in messages[(2, "left_out")]
    assert messages[(3, "skipped")] == "No spawn date."
    assert "Couldn't read the outcome" in messages[(4, "skipped")]
    assert messages[(5, "skipped")] == "No tank."
    assert "future" in messages[(6, "skipped")]
    assert body["rows_ready"] == 1
    assert _upload(client, "preview", b"Tank,Outcome\nT-01,good\n").status_code == 422
    assert _upload(client, "preview", b"Tank,Spawned\nT-01,3/2/2026\n").status_code == 422


def test_a_messy_european_run_sheet(client):
    """Titles over the header, semicolons, day-first dates, a Fert date column, and outcomes and counts typed by hand."""
    body = _upload(client, "preview", MESSY.read_bytes()).json()
    assert body["source"]["delimiter"] == "semicolons" and body["source"]["header_rows"] == [4]
    assert (body["date_order"], body["date_order_how"]) == ("dmy", "detected")
    assert body["notes"] == ["Rows 2 to 3, above the header, were read as a title or notes and not imported."]
    assert {c["header"]: c["field"] for c in body["columns"]}["Fert date"] == "spawn_date"
    rows = {r["code"]: r for r in body["rows"]}
    assert [(code, r["result"], r["outcome"], r["crash_day"]) for code, r in rows.items()] == [
        ("B01", "good", None, None), ("B02", "crashed", "discarded", None), ("B03", "crashed", "discarded", 9),
        ("B04", "crashed", "crashed", 7), ("B05", "good", "moved_to_setting", None), ("B06", "poor", None, None),
        ("B07", "crashed", "crashed", None), ("B08", "good", None, None),
    ]
    assert rows["B01"]["spawn_date"] == "2026-03-13" and rows["B07"]["spawn_date"] == "2026-05-03"
    assert rows["B08"]["spawn_date"] == "2026-05-11"  # "May 11", the year from the "2026 season" title
    assert rows["B03"]["end_date"] == "2026-04-11"  # nine days after spawning
    assert [rows[c]["stocked"] for c in ("B01", "B02", "B03", "B04", "B05", "B06")] == [
        12_000_000, 12_000_000, 12_000_000, 12_000_000, 11_000_000, None]
    assert [rows[c]["set_count"] for c in ("B01", "B05", "B06")] == [1_200_000, 2_400_000, 300_000]
    assert rows["B03"]["extra"] == {"min_ph": 7.6}
    problems = {(p["row"], p["column"]): p for p in body["problems"]}
    assert problems[(7, "Min pH")]["message"] == "'<7,6' was saved as 7.6, the limit it gave; the real value was lower."
    assert problems[(10, "Stocked")] == {"row": 10, "column": "Stocked", "kind": "left_out",
                                         "message": "'lots' isn't a number, so it was kept in the note."}
    assert problems[(13, "Outcome")]["kind"] == "skipped" and body["rows_skipped"] == 1

    _upload(client, "import", MESSY.read_bytes())
    runs = {b.code: b for b in _imported()}
    assert runs["B06"].note == "As written on the sheet: Stocked: lots; Min pH: 8,0*."
    assert runs["B04"].note == "smelled off" and runs["B03"].note == "As written on the sheet: Min pH: <7,6."
    assert runs["B03"].closed_on == date(2026, 4, 11) and runs["B05"].stocked == 11_000_000


def test_a_second_column_for_the_same_field_is_kept_not_dropped(client):
    sheet = b"Run,Tank,Spawned,Outcome,Outcome (lab)\nA1,T-01,3/2/2026,good,vibrio high\n"
    body = _upload(client, "preview", sheet).json()
    column = next(c for c in body["columns"] if c["header"] == "Outcome (lab)")
    assert column["note"] == "A second Outcome column, so it was kept as outcome_lab (text)."
    assert body["rows"][0]["extra"] == {"outcome_lab": "vibrio high"}


def test_a_run_sheet_in_an_excel_workbook(client):
    data = workbook({"Season 2026": [
        ["Run", "Tank", "Spawn", "Stocked", "Outcome", "Set"],
        ["R1", "T-01", date(2026, 3, 4), 12000000, "set ok", 300000],
        ["R2", "T-02", date(2026, 3, 11), "1.2e7", "crash d7", None],
    ]})
    upload = {"file": ("season.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    body = client.post("/api/runs/preview", files=upload).json()
    assert body["source"]["kind"] == "xlsx" and body["source"]["sheet"] == "Season 2026"
    assert body["date_order_how"] == "not_needed"  # Excel's own dates need no reading order
    assert [(r["code"], r["spawn_date"], r["stocked"], r["result"], r["crash_day"]) for r in body["rows"]] == [
        ("R1", "2026-03-04", 12_000_000, "good", None), ("R2", "2026-03-11", 12_000_000, "crashed", 7)]
    assert client.post("/api/runs/import", files=upload, data={"date_order": "dmy"}).json()["rows_saved"] == 2
    old = client.post("/api/runs/preview", files={"file": ("season.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "x")})
    assert old.status_code == 422 and ".xlsx or CSV" in old.json()["detail"]


# ---------------------------------------------------------------- the comparison


def _runs(temps_good, temps_bad, **labels) -> list[compare.RunFacts]:
    runs = [compare.RunFacts(i, f"G{i}", "good", {"t": t}, {k: v[i] for k, v in labels.items() if i < len(v)})
            for i, t in enumerate(temps_good)]
    offset = len(runs)
    runs += [compare.RunFacts(offset + i, f"B{i}", "crashed" if i % 2 else "poor", {"t": t}) for i, t in enumerate(temps_bad)]
    return runs


TEMP = compare.FactorInfo("t", "Temperature", "number", "run sheet")


def test_exact_rank_sum_p():
    assert compare.rank_sum_p([1, 2, 3], [4, 5, 6]) == pytest.approx(0.1)  # 2 of the 20 splits are this extreme
    assert compare.rank_sum_p([1, 2], [1, 2]) == pytest.approx(1.0)
    assert compare.rank_sum_p([7], []) == 1.0


def test_a_numeric_difference_is_found_and_worded_without_cause():
    result = compare.compare(_runs([24.0, 24.2, 24.5, 24.1, 24.3], [25.5, 25.8, 25.1, 26.0, 25.6]), [TEMP])
    factor = result.factors[0]
    assert result.enough_runs and factor.evidence == "clear" and factor.p_value < 0.01
    assert factor.median_bad == 25.6 and factor.median_good == 24.2 and factor.p_value == pytest.approx(2 / 252)
    assert factor.sentence.startswith("Bad runs had a higher median temperature than good runs: 25.6 against 24.2")
    words = " ".join([factor.sentence, *result.notes]).lower()
    assert "caus" not in words.replace("not causes", "").replace("real cause", "")
    assert any("not causes" in note for note in result.notes)


def test_too_few_runs_shows_the_numbers_but_calls_no_pattern():
    result = compare.compare(_runs([24.0, 24.2, 24.5], [25.5, 25.8, 25.1]), [TEMP])
    assert not result.enough_runs and "too few runs to call any pattern" in result.notes[0]
    factor = result.factors[0]
    assert factor.median_bad == 25.5 and "too few runs to say" in factor.sentence


def test_a_factor_with_too_little_data_is_marked_not_hidden():
    runs = _runs([24.0, 24.2, 24.5, 24.1, 24.3], [25.5, 25.8, 25.1, 26.0, 25.6])
    sparse = [compare.RunFacts(r.id, r.code, r.result, {**r.numbers, "x": 1.0} if r.id in (0, 5) else r.numbers) for r in runs]
    result = compare.compare(sparse, [TEMP, compare.FactorInfo("x", "Rare reading", "number", "run sheet")])
    rare = next(f for f in result.factors if f.key == "x")
    assert rare.evidence == "too_little_data" and rare.n_good == 1 and rare.n_bad == 1
    assert result.factors[-1].key == "x"  # ranked after the factors that could be compared


def test_categorical_table():
    runs = _runs([24.0] * 6, [24.0] * 6, src=["A", "A", "A", "B", "B", "B"])
    runs = [compare.RunFacts(r.id, r.code, r.result, r.numbers, r.labels or {"src": "C"}) for r in runs]
    result = compare.compare(runs, [compare.FactorInfo("src", "Broodstock source", "category", "record")])
    factor = result.factors[0]
    assert {(r.value, r.good, r.bad, r.share_bad) for r in factor.rows} == {("A", 3, 0, 0.0), ("B", 3, 0, 0.0), ("C", 0, 6, 100.0)}
    assert factor.evidence == "clear" and factor.sentence.startswith("6 of 6 runs with broodstock source C were bad (100%)")


def test_water_during_a_run_reads_only_its_window():
    t0 = datetime(2026, 5, 1, 8)
    readings = [
        (t0 - timedelta(days=1), {"temp_c": 30.0}),  # before spawn
        (t0, {"temp_c": 24.0, "ph": 7.9, "salinity_ppt": 29.0}),
        (t0 + timedelta(days=2), {"temp_c": 26.0, "ph": 7.7, "omega_arag": 1.8, "do_mgl": 6.5}),
        (t0 + timedelta(days=9), {"temp_c": 31.0}),  # after the end
    ]
    start, end = compare.run_window(date(2026, 5, 1), date(2026, 5, 5))
    found, count = compare.water_during(readings, start, end)
    assert count == 2
    assert found == {"water_mean_temp_c": 25.0, "water_max_temp_c": 26.0, "water_min_ph": 7.7, "water_mean_salinity_ppt": 29.0,
                     "water_min_omega": 1.8, "water_mean_do_mgl": 6.5}


def test_result_defaults_from_outcome():
    assert compare.result_of(None, "discarded") == "crashed" and compare.result_of(None, "harvested") == "good"
    assert compare.result_of("poor", "moved_to_setting") == "poor" and compare.result_of(None, None) is None


def test_the_example_season_shows_bad_runs_ran_warmer(client):
    _upload(client, "import", EXAMPLE.read_bytes())
    result = client.get("/api/runs/compare").json()
    # The 30 imported runs only: the example hatchery's finished batch is left out once real runs exist
    assert (result["n_good"], result["n_poor"], result["n_crashed"]) == (17, 7, 6) and result["enough_runs"]
    temp = _factor(result, "extra:avg_temp_c")
    assert temp["label"] == "Avg temp °C" and temp["n_good"] == 17 and temp["n_bad"] == 13
    assert (temp["median_good_text"], temp["median_bad_text"]) == ("24.9", "25.3")  # a modest gap, as made up
    assert temp["median_bad"] > temp["median_good"] and temp["evidence"] in ("clear", "some")
    assert result["factors"][0]["key"] == "extra:avg_temp_c"  # the strongest difference leads
    assert _factor(result, "extra:min_ph")["evidence"] in ("slight", "none")
    brood = _factor(result, "broodstock")
    assert {r["value"] for r in brood["rows"]} == {"Willapa wild", "Hood Canal line B", "Own selected F3"}
    assert sum(r["good"] + r["bad"] for r in brood["rows"]) == 30
    # Outcomes are not factors: set count and crash day would only restate the result
    assert not any(f["key"] in ("set_count", "crash_day", "extra:set_count") for f in result["factors"])
    for factor in result["factors"]:
        assert "caus" not in factor["sentence"].lower() and "diagnos" not in factor["sentence"].lower()


def test_a_six_run_subset_is_too_few(client):
    lines = EXAMPLE.read_text().splitlines()
    _upload(client, "import", "\n".join(lines[:8]).encode())
    result = client.get("/api/runs/compare").json()
    assert (result["n_good"], result["n_bad"]) == (3, 3) and not result["enough_runs"]
    assert "too few runs to call any pattern" in result["notes"][0]


def test_water_during_a_run_comes_from_the_water_log(client):
    _upload(client, "import", b"Run,Tank,Spawned,End date,Outcome\nW1,T-04,5/1/2026,5/5/2026,crashed\n")
    with Session(db.get_engine()) as session:
        tank = session.get(models.Tank, "T-04")
        session.add(models.WaterReading(tank_id="T-04", measured_at=datetime(2026, 5, 2, 8), temp_c=26.0, ph=7.70))
        session.add(models.WaterReading(line_id=tank.line_id, measured_at=datetime(2026, 5, 3, 8), temp_c=27.0, salinity_ppt=30.0))
        session.add(models.WaterReading(tank_id="T-05", measured_at=datetime(2026, 5, 3, 8), temp_c=35.0))  # another tank
        session.add(models.WaterReading(tank_id="T-04", measured_at=datetime(2026, 5, 9, 8), temp_c=35.0))  # after the end
        session.commit()
    run_id = next(r["id"] for r in client.get("/api/runs").json()["runs"] if r["code"] == "W1")
    water = client.get(f"/api/runs/{run_id}").json()["water"]
    assert water["readings"] == 2 and water["window"] == ["2026-05-01", "2026-05-05"]
    assert water["factors"]["water_mean_temp_c"] == 26.5 and water["factors"]["water_max_temp_c"] == 27.0
    assert water["factors"]["water_min_ph"] == 7.7 and water["factors"]["water_mean_salinity_ppt"] == 30.0


def test_run_detail_and_its_algae_and_lab_forms(client):
    run = next(r for r in client.get("/api/runs").json()["runs"] if r["status"] == "active")
    feed = client.post(f"/api/runs/{run['id']}/algae", json={"species_or_strain": "Chaetoceros calcitrans", "amount": "40 L",
                                                             "culture_batch": "CC-12"})
    assert feed.status_code == 201, feed.text
    lab = client.post(f"/api/runs/{run['id']}/labs", json={"sampled_on": date.today().isoformat(), "test": "TCBS plate",
                                                           "result": "120 CFU/mL", "lab": "In house"})
    assert lab.status_code == 201, lab.text
    detail = client.get(f"/api/runs/{run['id']}").json()
    assert [f["species_or_strain"] for f in detail["algae"]] == ["Chaetoceros calcitrans"]
    assert detail["labs"][0]["result"] == "120 CFU/mL" and detail["checks"] and detail["result"] is None
    assert client.post(f"/api/runs/{run['id']}/labs", json={"sampled_on": "2099-01-01", "test": "x", "result": "y"}).status_code == 422
    assert client.post(f"/api/runs/{run['id']}/algae", json={"species_or_strain": " "}).status_code == 422
    assert client.delete(f"/api/runs/{run['id']}/algae/{feed.json()['id']}").status_code == 204
    assert client.delete(f"/api/runs/{run['id'] + 999}/labs/{lab.json()['id']}").status_code == 404
    assert client.get("/api/runs/999999").status_code == 404


def test_the_access_gate_covers_runs(client, monkeypatch):
    monkeypatch.setenv("THETIS_ACCESS_CODE", "tidepool")
    for method, path in (("get", "/api/runs"), ("get", "/api/runs/compare"), ("get", "/api/runs/imports"), ("get", "/api/runs/1"),
                         ("post", "/api/runs/preview"), ("post", "/api/runs/import"), ("delete", "/api/runs/imports/1"),
                         ("post", "/api/runs/1/labs"), ("post", "/api/runs/1/algae")):
        assert getattr(client, method)(path).status_code == 401, path
    assert _imported() == []


# ---------------------------------------------------------------- pathogen patterns


def _bacterial():
    t0 = datetime(2026, 10, 1, 9)
    checks = [
        CheckData(id=1, sampled_at=t0, live_est=4e6, pct_dead=8.0, pct_abnormal=5.0, mean_len_um=100.0, cv=0.1, gut=0.5,
                  omega_arag=2.9),
        CheckData(id=2, sampled_at=t0 + timedelta(days=2), live_est=3e6, pct_dead=24.0, pct_abnormal=5.0, mean_len_um=101.0,
                  cv=0.1, gut=0.18, omega_arag=2.9),
    ]
    return assess(checks, BatchData(date(2026, 9, 28), 5_000_000), "larval", config.DEFAULTS)


def test_pathogen_names_are_off_by_default():
    cfg, named = dict(config.DEFAULTS), {**config.DEFAULTS, "show_pathogen_patterns": True}
    assert cfg["show_pathogen_patterns"] is False and cfg["show_doses"] is False
    a = _bacterial()
    assert a.pattern == "bacterial"
    assert title_for(a, cfg) == "Dead larvae rising and guts emptying" and title_for(a) == title_for(a, cfg)
    assert chip_for("bacterial", "L1", False, cfg) == "Deaths rising"
    brief = [TankBrief("T-03", "critical", "bacterial", "L1", True)]
    assert summary_for(brief, {}, datetime(2026, 10, 3), cfg) == "T-03 shows a pattern that matches rising deaths with emptying guts."
    assert [p.action for p in actions_for(a, "T-03", "L1", False, cfg)] == ["isolate", "restock"]
    why, _ = why_for("bacterial", cfg)
    for text in (title_for(a, cfg), why, summary_for(brief, {}, datetime(2026, 10, 3), cfg)):
        assert "bacteri" not in text.lower() and "vibrio" not in text.lower() and "outbreak" not in text.lower()
    # Turned on, the named pattern and its plating step come back
    assert title_for(a, named) == "Pattern matches a bacterial outbreak"
    assert [p.action for p in actions_for(a, "T-03", "L1", False, named)] == ["isolate", "sample_vibrio", "restock"]


def test_a_hatchery_without_the_setting_sees_no_pathogen_on_its_pages():
    run_seed(full=True, reset=True)  # T-03 already shows the pattern
    with TestClient(app) as client:
        _no_pathogen_on_pages(client)


def _no_pathogen_on_pages(client: TestClient) -> None:
    named = client.get("/api/advisor").json()
    assert any("bacterial outbreak" in r["title"] for r in named["risks"])  # the example hatchery has the setting on
    assert client.patch("/api/settings", json={"show_pathogen_patterns": False}).json()["show_pathogen_patterns"] is False
    advisor = client.get("/api/advisor").json()
    t03 = next(r for r in advisor["risks"] if r["id"] == "tank-T-03")
    assert t03["title"] == "T-03: dead larvae rising and guts emptying"
    # The plating step is no longer recommended. One the example already raised stays until a person answers it,
    # as every raised step does.
    vibrio = [s for s in t03["steps"] if s["action"] == "sample_vibrio"]
    assert all(s["status"] == "pending" and s["id"] is not None for s in vibrio)
    floor = client.get("/api/floor").json()
    tank = client.get("/api/tanks/T-03").json()
    risk_words = [f"{r['title']} {r['why']}" for r in advisor["risks"]]
    for text in (*risk_words, floor["summary"], tank["title"], tank["chip"], str(tank["reason"])):
        lowered = text.lower()
        assert "outbreak" not in lowered and "vibrio" not in lowered and "bacterial pattern" not in lowered, text[:200]


def test_example_runs_stay_out_once_the_hatchery_has_its_own(client):
    before = client.get("/api/runs/compare").json()
    assert before["n_good"] + before["n_bad"] == 1  # only the example's finished batch
    lines = EXAMPLE.read_text().splitlines()
    _upload(client, "import", "\n".join(lines[:8]).encode())
    after = client.get("/api/runs/compare").json()
    assert after["n_good"] + after["n_bad"] == 6


def test_new_tanks_join_the_only_line_so_its_water_log_counts(client):
    # Two lines: which one a new tank is on is unknown, so it gets none and the preview says so
    preview = _upload(client, "preview", EXAMPLE.read_bytes()).json()
    assert any("no seawater line" in n for n in preview["notes"])
    with Session(db.get_engine()) as session:
        session.delete(session.get(models.Line, "L2"))
        for tank in session.exec(select(models.Tank).where(models.Tank.line_id == "L2")):
            tank.line_id = "L1"
            session.add(tank)
        session.commit()
    preview = _upload(client, "preview", EXAMPLE.read_bytes()).json()
    assert any("Line 1 seawater line" in n for n in preview["notes"])
    _upload(client, "import", EXAMPLE.read_bytes())
    with Session(db.get_engine()) as session:
        assert session.get(models.Tank, "T-11").line_id == "L1"
