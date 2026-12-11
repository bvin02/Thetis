"""Load every tank's current state from the database and run the rules over it."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlmodel import Session, or_, select

from app import config, models
from app.rules.assess import Assessment, LineAlert, assess, line_alert
from app.rules.readings import WATER_KEYS, Reading, topped_up
from app.rules.series import BatchData, CheckData, day_of


def settings_for(hatchery: models.Hatchery | None) -> dict:
    """DEFAULTS, overridden by the hatchery's own settings."""
    cfg = dict(config.DEFAULTS)
    if hatchery is not None and hatchery.settings:
        cfg.update(hatchery.settings)
    return cfg


def check_data(check: models.Check) -> CheckData:
    return CheckData(
        id=check.id,
        sampled_at=check.sampled_at,
        live_est=check.live_est,
        pct_dead=check.pct_dead,
        pct_abnormal=check.pct_abnormal,
        mean_len_um=check.mean_len_um,
        cv=check.cv,
        gut=check.gut,
        temp_c=check.temp_c,
        ph=check.ph,
        omega_arag=check.omega_arag,
        do_mgl=check.do_mgl,
    )


def batch_data(batch: models.Batch) -> BatchData:
    return BatchData(spawn_date=batch.spawn_date, stocked=batch.stocked)


def check_reading(check: models.Check) -> Reading:
    return Reading(at=check.sampled_at, values={k: getattr(check, k) for k in WATER_KEYS})


def log_reading(reading: models.WaterReading) -> Reading:
    return Reading(at=reading.measured_at, values={k: getattr(reading, k) for k in WATER_KEYS})


def log_for_tank(readings: Iterable[models.WaterReading], tank: models.Tank) -> list[Reading]:
    """The water-log readings that apply to a tank, oldest first: its own, and every one taken on its line."""
    return [
        log_reading(r) for r in readings
        if r.tank_id == tank.id or (tank.line_id is not None and r.line_id == tank.line_id)
    ]


def log_start(spawn_date: date, cfg: dict) -> datetime:
    """The oldest water-log reading a batch's checks can read."""
    return datetime.combine(spawn_date, time()) - timedelta(hours=cfg["line_reading_window_h"])


def tank_log(session: Session, tank: models.Tank, since: datetime) -> list[Reading]:
    on_tank = models.WaterReading.tank_id == tank.id
    where = or_(on_tank, models.WaterReading.line_id == tank.line_id) if tank.line_id else on_tank
    rows = session.exec(
        select(models.WaterReading).where(where, models.WaterReading.measured_at >= since)
        .order_by(models.WaterReading.measured_at, models.WaterReading.id)
    )
    return [log_reading(r) for r in rows]


def series_for(checks: Sequence[models.Check], log: Sequence[Reading], cfg: dict, now: datetime | None = None) -> list[CheckData]:
    """The batch's checks as the rules read them, each check's water topped up from the water log.

    Each check reads the log up to its own time, so a saved snapshot and its replay never read a later reading. With
    `now`, the latest check reads the log up to now: the tank's current state, which a newer reading can change.
    """
    window = timedelta(hours=cfg["line_reading_window_h"])
    last = len(checks) - 1
    return [
        topped_up(check_data(c), log, window, now if now is not None and i == last else c.sampled_at)
        for i, c in enumerate(checks)
    ]


@dataclass
class TankState:
    tank: models.Tank
    room: models.Room
    line: models.Line | None
    batch: models.Batch | None = None  # the active batch, if any
    checks: list[models.Check] = field(default_factory=list)  # the active batch's, oldest first
    data: list[CheckData] = field(default_factory=list)
    assessment: Assessment | None = None
    level: str = "empty"
    alert: LineAlert | None = None
    all_batches: list[models.Batch] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.tank.id

    @property
    def line_id(self) -> str | None:
        return self.tank.line_id

    @property
    def active(self) -> bool:
        return self.batch is not None

    @property
    def kind(self) -> str:
        return self.room.kind

    @property
    def latest(self) -> models.Check | None:
        return self.checks[-1] if self.checks else None

    def day(self, now: datetime) -> int | None:
        return day_of(now, self.batch.spawn_date) if self.batch else None


@dataclass
class World:
    now: datetime
    hatchery: models.Hatchery | None
    cfg: dict
    rooms: dict[str, models.Room]
    lines: dict[str, models.Line]
    tanks: dict[str, TankState]
    alerts: dict[str, LineAlert]
    checks_by_batch: dict[int, list[models.Check]]
    water_log: list[models.WaterReading] = field(default_factory=list)  # since the oldest running batch, oldest first

    @property
    def is_example(self) -> bool:
        return bool(self.hatchery and self.hatchery.is_example) or any(t.tank.is_example for t in self.tanks.values())


def load_world(session: Session, now: datetime | None = None) -> World:
    now = now or datetime.now()
    hatchery = session.get(models.Hatchery, 1)
    cfg = settings_for(hatchery)
    rooms = {r.id: r for r in session.exec(select(models.Room))}
    lines = {x.id: x for x in session.exec(select(models.Line))}
    tanks = sorted(session.exec(select(models.Tank)), key=lambda t: (rooms[t.room_id].kind == "setting", t.id))
    batches = list(session.exec(select(models.Batch).order_by(models.Batch.spawn_date)))

    checks_by_batch: dict[int, list[models.Check]] = defaultdict(list)
    for check in session.exec(select(models.Check).order_by(models.Check.sampled_at, models.Check.id)):
        checks_by_batch[check.batch_id].append(check)

    states: dict[str, TankState] = {}
    for tank in tanks:
        states[tank.id] = TankState(tank=tank, room=rooms[tank.room_id], line=lines.get(tank.line_id or ""))
    for batch in batches:
        state = states.get(batch.tank_id)
        if state is None:
            continue
        state.all_batches.append(batch)
        if batch.status == "active":
            state.batch = batch

    running = [s.batch.spawn_date for s in states.values() if s.batch is not None]
    since = log_start(min(running, default=now.date()), cfg)
    water_log = list(session.exec(
        select(models.WaterReading).where(models.WaterReading.measured_at >= since)
        .order_by(models.WaterReading.measured_at, models.WaterReading.id)
    ))

    for state in states.values():
        if state.batch is None:
            continue
        state.checks = checks_by_batch.get(state.batch.id, [])
        state.data = series_for(state.checks, log_for_tank(water_log, state.tank), cfg, now)
        state.assessment = assess(state.data, batch_data(state.batch), state.kind, cfg)
        state.level = state.assessment.level

    alerts: dict[str, LineAlert] = {}
    for line_id in lines:
        on_line = {s.id: s.data for s in states.values() if s.line_id == line_id and s.active}
        alert = line_alert(line_id, on_line, now, cfg)
        if alert is not None:
            alerts[line_id] = alert
    for state in states.values():
        state.alert = alerts.get(state.line_id or "")

    return World(now=now, hatchery=hatchery, cfg=cfg, rooms=rooms, lines=lines, tanks=states, alerts=alerts,
                 checks_by_batch=checks_by_batch, water_log=water_log)
