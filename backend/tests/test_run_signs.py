"""Signals hatchery staff named for crashes: bacterial counts, algae quality, microscope signs and the first day's water,
as records and as factors in the good-versus-bad comparison."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import config, db, models
from app.main import app
from app.rules import compare
from app.rules.lab import kind_of_test, log_count, read_count
from app.seed import run_seed
from app.services.run_import import read_sign, run_field_for


@pytest.fixture()
def client():
    run_seed(full=False, reset=True)
    with TestClient(app) as test_client:
        yield test_client


# ---------------------------------------------------------------- reading a count


@pytest.mark.parametrize(("text", "value", "unit", "bound", "flag"), [
    ("2.4e3 CFU/mL", 2400, "CFU/mL", None, None),
    ("2,400 cfu/ml", 2400, "CFU/mL", None, None),
    ("2.4 x 10^3 CFU/mL", 2400, "CFU/mL", None, None),
    ("2.4×10³ cfu/ml", 2400, "CFU/mL", None, None),
    ("1.2E+04 CFU/100 mL", 120, "CFU/mL", None, None),  # per 100 mL, read per mL
    ("3 cfu ml-1", 3, "CFU/mL", None, None),
    ("50 CFU/g", 50, "CFU/g", None, None),
    ("<10", 10, None, "<", None),
    ("< 10 CFU/mL", 10, "CFU/mL", "<", None),
    (">300 colonies", 300, "colonies", ">", None),
    ("120", 120, None, None, None),
    ("TNTC", None, None, None, "tntc"),
    ("too numerous to count", None, None, None, "tntc"),
    ("low", None, None, None, None),
    ("negative", None, None, None, None),
    ("3 days", None, None, None, None),
])
def test_counts_as_labs_write_them(text, value, unit, bound, flag):
    count = read_count(text)
    assert (count.value, count.unit, count.bound, count.flag) == (value, unit, bound, flag)


@pytest.mark.parametrize(("test", "kind"), [
    ("Vibrio", "vibrio"), ("Vibrio spp. count", "vibrio"), ("V. coralliilyticus qPCR", "vibrio"),
    ("TCBS plate count", "tcbs"), ("Vibrio (TCBS)", "tcbs"), ("Total marine bacteria", "total"),
    ("Marine agar plate", "total"), ("HPC", "total"), ("Ammonia", "other"), ("Dermo", "other"),
])
def test_test_kinds(test, kind):
    assert kind_of_test(test) == kind


def test_log_of_a_zero_count_is_kept_lowest():
    assert log_count(0) == 0 and log_count(1000) == pytest.approx(3)


# ---------------------------------------------------------------- editing a run's record


def _active(client: TestClient) -> dict:
    return next(r for r in client.get("/api/runs").json()["runs"] if r["status"] == "active")


def test_a_lab_result_is_read_and_can_be_edited(client):
    run = _active(client)
    added = client.post(f"/api/runs/{run['id']}/labs", json={"sampled_on": date.today().isoformat(), "test": "TCBS plate",
                                                             "result": "2.4e3 CFU/mL"})
    assert added.status_code == 201, added.text
    lab = added.json()
    assert (lab["test_kind"], lab["count"], lab["count_unit"], lab["count_text"]) == ("tcbs", 2400, "CFU/mL", "2,400 CFU/mL")
    changed = client.patch(f"/api/runs/{run['id']}/labs/{lab['id']}", json={"result": "<10", "note": "re-plated"}).json()
    assert changed["result"] == "<10" and changed["count_bound"] == "<" and changed["count_text"] == "at most 10"
    assert changed["test"] == "TCBS plate" and changed["note"] == "re-plated"
    flagged = client.patch(f"/api/runs/{run['id']}/labs/{lab['id']}", json={"result": "TNTC"}).json()
    assert flagged["count"] is None and flagged["count_flag"] == "tntc" and flagged["result"] == "TNTC"
    assert client.patch(f"/api/runs/{run['id']}/labs/{lab['id']}", json={"test": " "}).status_code == 422
    assert client.patch(f"/api/runs/{run['id']}/labs/{lab['id']}", json={"result": None}).status_code == 422
    assert client.patch(f"/api/runs/{run['id']}/labs/999999", json={"result": "1"}).status_code == 404
    with Session(db.get_engine()) as session:
        assert session.get(models.LabResult, lab["id"]).test == "TCBS plate"  # the rejected change wasn't saved


def test_algae_composition_is_saved_and_checked(client):
    run = _active(client)
    feed = client.post(f"/api/runs/{run['id']}/algae", json={"species_or_strain": "Iso", "lipid_pct": 18.5}).json()
    assert feed["lipid_pct"] == 18.5 and feed["protein_pct"] is None
    url = f"/api/runs/{run['id']}/algae/{feed['id']}"
    changed = client.patch(url, json={"protein_pct": 40, "carb_pct": 12}).json()
    assert (changed["lipid_pct"], changed["protein_pct"], changed["carb_pct"]) == (18.5, 40, 12)
    assert client.patch(url, json={"carb_pct": 50}).status_code == 422  # adds up to more than 100%
    assert client.patch(url, json={"lipid_pct": 120}).status_code == 422
    assert client.patch(url, json={"lipid_pct": None}).json()["lipid_pct"] is None
    assert client.patch(url, json={"species_or_strain": None}).status_code == 422


def test_result_crash_day_and_signs_can_be_edited(client):
    run = _active(client)
    url = f"/api/runs/{run['id']}"
    body = client.patch(url, json={"result": "crashed", "crash_day": 8, "feeding_stopped_day": 4, "gutballs_day": 5}).json()
    assert body["result"] == "crashed" and body["crash_day"] == 8
    assert body["signs"] == {"feeding_stopped_day": 4, "stalled_development": None, "stalled_day": None,
                             "gutballs_seen": True, "gutballs_day": 5}  # a day means it was seen
    assert client.patch(url, json={"stalled_development": False}).json()["signs"]["stalled_development"] is False
    assert client.patch(url, json={"stalled_day": 3}).status_code == 422  # a day, but it says not stalled
    assert client.patch(url, json={"crash_day": 400}).status_code == 422
    assert client.patch(url, json={"result": "fine"}).status_code == 422
    cleared = client.patch(url, json={"result": None, "crash_day": None}).json()
    assert cleared["result"] is None and cleared["crash_day"] is None and cleared["signs"]["feeding_stopped_day"] == 4
    assert client.get(url).json()["signs"]["gutballs_day"] == 5
    assert client.patch("/api/runs/999999", json={"result": "good"}).status_code == 404


# ---------------------------------------------------------------- the comparison


def _season(client: TestClient, n_good: int = 6, n_bad: int = 6) -> dict[str, int]:
    rows = ["Run,Tank,Spawned,End date,Outcome"]
    for i in range(n_good + n_bad):
        spawn = date(2026, 3, 2) + timedelta(days=7 * i)
        rows.append(f"R{i:02},T-0{1 + i % 4},{spawn.isoformat()},{(spawn + timedelta(days=18)).isoformat()},"
                    f"{'good' if i < n_good else 'crashed'}")
    assert client.post("/api/runs/import", files={"file": ("s.csv", "\n".join(rows).encode(), "text/csv")}).status_code == 200
    return {r["code"]: r["id"] for r in client.get("/api/runs").json()["runs"] if r["code"].startswith("R")}


def _factor(result: dict, key: str) -> dict:
    return next(f for f in result["factors"] if f["key"] == key)


def test_new_factors_appear_only_once_some_run_has_them(client):
    _season(client)
    result = client.get("/api/runs/compare").json()
    keys = {f["key"] for f in result["factors"]}
    assert not any(k.startswith(("lab:", "algae_", "sign_", "first_")) for k in keys)
    assert {g["key"] for g in result["groups"]} == {"record", "water"}
    assert all(f["group"] in ("record", "water") for f in result["factors"])


def test_bacteria_algae_and_signs_become_factors(client):
    runs = _season(client)
    codes = sorted(runs)
    good, bad = codes[:6], codes[6:]
    vibrio = {c: v for c, v in zip(good + bad, [
        "120 CFU/mL", "<10", "300", "80 cfu/ml", "2.0e2 CFU/mL", "150",
        "4.1e3 CFU/mL", "900", "2,500 CFU/mL", "TNTC", "1.2 x 10^4 CFU/mL", "60 CFU/g"], strict=True)}
    for code, text in vibrio.items():
        rid = runs[code]
        client.post(f"/api/runs/{rid}/labs", json={"sampled_on": "2026-03-05", "test": "Vibrio count", "result": text})
        # A lower count earlier in the same run: the factor uses the highest
        client.post(f"/api/runs/{rid}/labs", json={"sampled_on": "2026-03-03", "test": "Vibrio count", "result": "5 CFU/mL"})
        client.post(f"/api/runs/{rid}/labs", json={"sampled_on": "2026-03-04", "test": "Ammonia", "result": "0.2 mg/L"})
    for i, code in enumerate(codes):
        client.post(f"/api/runs/{runs[code]}/algae", json={"species_or_strain": "Iso", "lipid_pct": 20 - (i >= 6) * 4 + i % 3,
                                                           "protein_pct": 40})
    for code in bad[:4]:
        assert client.patch(f"/api/runs/{runs[code]}", json={"gutballs_day": 4, "feeding_stopped_day": 3}).status_code == 200
    for code in good[:4]:
        client.patch(f"/api/runs/{runs[code]}", json={"gutballs_seen": False})

    result = client.get("/api/runs/compare").json()
    v = _factor(result, "lab:vibrio")
    assert v["label"] == "Vibrio count, highest in the run (log10 CFU/mL)" and v["group"] == "lab" and v["source"] == "lab results"
    # TNTC has no highest count, so that run is left out; the CFU/g count is left out of its run, and the notes say so
    assert (v["n_good"], v["n_bad"]) == (6, 5)
    assert v["median_bad"] > v["median_good"]
    notes = " ".join(result["notes"])
    assert "too many to count" in notes and "unit other than CFU/mL" in notes and '"<10"' in notes
    assert not any(f["key"] == "lab:other" for f in result["factors"])  # ammonia isn't a count to compare

    lipid = _factor(result, "algae_lipid_pct")
    assert lipid["group"] == "algae" and lipid["n_good"] == 6 and lipid["median_bad"] < lipid["median_good"]
    protein = _factor(result, "algae_protein_pct")
    assert protein["evidence"] == "no_variation"

    gut = _factor(result, "sign_gutballs")
    assert gut["group"] == "signs" and gut["kind"] == "category"
    assert {(r["value"], r["good"], r["bad"]) for r in gut["rows"]} == {("Yes", 0, 4), ("No", 4, 0)}
    stopped = _factor(result, "sign_feeding_stopped_day")
    assert stopped["evidence"] == "too_little_data" and (stopped["n_good"], stopped["n_bad"]) == (0, 4)  # listed, not hidden
    assert "blank means not recorded" in notes
    assert [g["key"] for g in result["groups"]] == ["record", "water", "lab", "algae", "signs"]
    for factor in result["factors"]:
        assert "diagnos" not in factor["sentence"].lower() and "caus" not in factor["sentence"].lower()


def test_water_in_the_first_24_hours(client):
    runs = _season(client, 1, 0)
    rid = runs["R00"]
    with Session(db.get_engine()) as session:
        batch = session.get(models.Batch, rid)
        tank = session.get(models.Tank, batch.tank_id)
        start = datetime.combine(batch.spawn_date, datetime.min.time())
        session.add(models.WaterReading(tank_id=tank.id, measured_at=start + timedelta(hours=6), temp_c=27.0, ph=7.6))
        session.add(models.WaterReading(line_id=tank.line_id, measured_at=start + timedelta(hours=20), temp_c=26.0))
        session.add(models.WaterReading(tank_id=tank.id, measured_at=start + timedelta(hours=30), temp_c=22.0, ph=8.0))
        session.add(models.WaterReading(tank_id="T-04" if tank.id != "T-04" else "T-03",
                                        measured_at=start + timedelta(hours=2), temp_c=35.0))  # another tank
        session.commit()
    water = client.get(f"/api/runs/{rid}").json()["water"]
    assert water["first_readings"] == 2
    assert water["first"] == {"first_mean_temp_c": 26.5, "first_max_temp_c": 27.0, "first_min_ph": 7.6}
    assert water["factors"]["water_mean_temp_c"] == 25.0  # the whole run includes the reading on day 2
    assert [r["label"] for r in water["first_rows"]][:2] == ["Mean temperature °C, first 24 h", "Highest temperature °C, first 24 h"]
    result = client.get("/api/runs/compare").json()
    first = _factor(result, "first_mean_temp_c")
    assert first["group"] == "water_first" and first["label"] == "Mean temperature °C, first 24 h"
    assert not any(f["key"] == "first_mean_salinity_ppt" for f in result["factors"])  # no run has it
    assert any("midnight on the spawn date" in n for n in result["notes"])


def test_first_window_is_24_hours_from_midnight():
    start, end = compare.first_window(date(2026, 5, 1))
    assert (start, end) == (datetime(2026, 5, 1), datetime(2026, 5, 2))
    found, count = compare.water_first([(datetime(2026, 5, 1, 23), {"temp_c": 24.0}),
                                        (datetime(2026, 5, 2, 1), {"temp_c": 30.0})], date(2026, 5, 1))
    assert count == 1 and found == {"first_mean_temp_c": 24.0, "first_max_temp_c": 24.0}


def test_lab_rows_saved_before_counts_were_read_are_read_in_the_comparison(client):
    runs = _season(client, 3, 3)
    with Session(db.get_engine()) as session:
        for code, rid in runs.items():
            session.add(models.LabResult(batch_id=rid, sampled_on=date(2026, 3, 5), test="Vibrio",
                                         result="900 CFU/mL" if code >= "R03" else "90 CFU/mL"))
        session.commit()
        assert all(lab.test_kind is None for lab in session.exec(select(models.LabResult)))
    detail = client.get(f"/api/runs/{runs['R00']}").json()
    assert detail["labs"][0]["count"] == 90 and detail["labs"][0]["test_kind"] == "vibrio"
    factor = _factor(client.get("/api/runs/compare").json(), "lab:vibrio")
    assert (factor["median_good_text"], factor["median_bad_text"]) == ("1.95", "2.95")


# ---------------------------------------------------------------- the run sheet


@pytest.mark.parametrize(("header", "expected"), [
    ("Vibrio CFU/mL", "bacteria"), ("TCBS count", "bacteria"), ("Total bacteria", "bacteria"), ("Marine agar", "bacteria"),
    ("Algae lipid %", "algae_lipid"), ("Lipid (%)", "algae_lipid"), ("Protein %", "algae_protein"), ("Carbs %", "algae_carb"),
    ("Stopped feeding", "feeding_stopped"), ("Feeding stopped day", "feeding_stopped"), ("Empty guts day", "feeding_stopped"),
    ("Stalled", "stalled"), ("Stalled development", "stalled"), ("Gutballs", "gutballs"), ("Gut balls", "gutballs"),
    ("Gutballs day", "gutballs"), ("Algae", "algae"), ("Feed", "algae"), ("Crash day", "crash_day"),
])
def test_sign_and_lab_headers(header, expected):
    assert run_field_for(header) == expected


@pytest.mark.parametrize(("text", "read"), [
    ("yes", (True, None)), ("Y", (True, None)), ("x", (True, None)), ("day 4", (True, 4)), ("d4", (True, 4)),
    ("4", (True, 4)), ("yes d4", (True, 4)), ("y (day 4)", (True, 4)), ("4 days", (True, 4)), ("no", (False, None)),
    ("N", (False, None)), ("", (None, None)), ("-", (None, None)),
])
def test_signs_as_staff_write_them(text, read):
    assert read_sign(text) == read


def test_an_unreadable_sign_is_an_error():
    for text in ("maybe", "some", "day four"):
        with pytest.raises(ValueError):
            read_sign(text)


SIGNS_SHEET = (
    "Run,Tank,Spawned,End date,Outcome,Vibrio CFU/mL,TCBS count,Algae,Lipid %,Protein %,Stopped feeding,Stalled,Gut balls\n"
    "Q1,T-01,3/2/2026,3/20/2026,good,120,<10,Iso + Chaet,21,38,,no,no\n"
    "Q2,T-02,3/9/2026,3/16/2026,crashed,2.4e3,TNTC,,17.5%,40,d3,yes,x\n"
    "Q3,T-03,3/16/2026,3/25/2026,poor,high,3 days,Iso,120,,yes,maybe,day 5\n"
)


def _upload(client: TestClient, path: str, data: bytes):
    return client.post(f"/api/runs/{path}", files={"file": ("runs.csv", data, "text/csv")})


def test_the_run_sheet_carries_counts_algae_shares_and_signs(client):
    preview = _upload(client, "preview", SIGNS_SHEET.encode()).json()
    fields = {c["header"]: c["field"] for c in preview["columns"]}
    assert fields["Vibrio CFU/mL"] == fields["TCBS count"] == "bacteria" and fields["Gut balls"] == "gutballs"
    rows = {r["code"]: r for r in preview["rows"]}
    assert rows["Q1"]["labs"] == [{"test": "Vibrio CFU/mL", "result": "120 CFU/mL"}, {"test": "TCBS count", "result": "<10"}]
    assert rows["Q2"]["signs"] == {"feeding_stopped_day": 3, "stalled_development": True, "gutballs_seen": True}
    assert rows["Q2"]["algae_pct"] == {"lipid_pct": 17.5, "protein_pct": 40}
    assert rows["Q3"]["signs"] == {"gutballs_seen": True, "gutballs_day": 5}
    problems = {(p["row"], p["column"]): p for p in preview["problems"]}
    assert problems[(3, "TCBS count")]["message"].startswith("'TNTC' is too many to count")
    assert problems[(4, "Vibrio CFU/mL")]["message"].startswith("'high' isn't a count")
    assert problems[(4, "Stalled")]["kind"] == "left_out" and problems[(4, "Stopped feeding")]["kind"] == "left_out"
    assert problems[(4, "Algae lipid %")]["kind"] == "left_out"

    import_id = _upload(client, "import", SIGNS_SHEET.encode()).json()["import_id"]
    with Session(db.get_engine()) as session:
        runs = {b.code: b for b in session.exec(select(models.Batch).where(models.Batch.import_id == import_id))}
        q2, q3 = runs["Q2"], runs["Q3"]
        assert (q2.feeding_stopped_day, q2.stalled_development, q2.gutballs_seen, q2.gutballs_day) == (3, True, True, None)
        assert q3.note == ("As written on the sheet: Algae lipid %: 120; Stopped feeding: yes; Stalled: maybe.")
        assert q3.stalled_development is None and q3.feeding_stopped_day is None
        labs = session.exec(select(models.LabResult).where(models.LabResult.batch_id == q2.id)
                            .order_by(models.LabResult.id)).all()
        assert [(lab.test_kind, lab.count, lab.count_unit, lab.count_flag) for lab in labs] == [
            ("vibrio", 2400, "CFU/mL", None), ("tcbs", None, None, "tntc")]
        assert labs[0].sampled_on == q2.spawn_date and "no sample date" in labs[0].note
        feed = session.exec(select(models.AlgaeFeed).where(models.AlgaeFeed.batch_id == q2.id)).one()
        assert (feed.species_or_strain, feed.lipid_pct, feed.protein_pct) == ("Not named on the sheet", 17.5, 40)
    result = client.get("/api/runs/compare").json()
    algae = next(f for f in result["factors"] if f["key"] == "algae")
    assert {r["value"] for r in algae["rows"]} == {"Chaet + Iso", "Iso"}  # the placeholder isn't an algae
    assert client.delete(f"/api/runs/imports/{import_id}").status_code == 204
    with Session(db.get_engine()) as session:
        assert session.exec(select(models.LabResult)).all() == [] and session.exec(select(models.AlgaeFeed)).all() == []
        assert not session.exec(select(models.Batch).where(models.Batch.code.in_(["Q1", "Q2", "Q3"]))).all()


def test_the_example_season_with_lab_counts_and_signs(client):
    """The second example file: made up, so the test checks it reads whole, not what it shows."""
    data = (config.FIXTURES_DIR / "runs" / "example_season_lab_and_signs.csv").read_bytes()
    assert data.startswith(b"# EXAMPLE DATA")
    body = _upload(client, "import", data).json()
    assert body["rows_saved"] == 24 and body["rows_skipped"] == 0 and body["cells_left_out"] == 0
    result = client.get("/api/runs/compare").json()
    assert result["enough_runs"] and [g["key"] for g in result["groups"]] == ["record", "water", "lab", "algae", "signs"]
    keys = {f["key"] for f in result["factors"]}
    assert {"lab:vibrio", "lab:tcbs", "algae_lipid_pct", "algae_protein_pct", "sign_gutballs", "sign_stalled"} <= keys
    assert _factor(result, "lab:vibrio")["n_good"] + _factor(result, "lab:vibrio")["n_bad"] == 24
    assert _factor(result, "lab:tcbs")["n_good"] + _factor(result, "lab:tcbs")["n_bad"] == 23  # one TNTC
