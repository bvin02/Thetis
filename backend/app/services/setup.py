"""Hatchery setup: the hatchery's details, its rooms, seawater lines and tanks."""
from __future__ import annotations

from sqlmodel import Session, func, select

from app import models
from app.rules.text import join_names
from app.services.consent import consent_view


def initials_of(name: str) -> str:
    """"Dana Ortiz" -> "DO"."""
    return "".join(part[0] for part in name.split()[:2]).upper()


def _count(session: Session, column, value: str) -> int:
    return session.exec(select(func.count()).select_from(column.table).where(column == value)).one()


def tank_blocker(session: Session, tank_id: str) -> str | None:
    """Why a tank can't be deleted, or None. Its batches, checks and decisions are history to keep."""
    if _count(session, models.Batch.tank_id, tank_id) or _count(session, models.Check.tank_id, tank_id):
        return f"{tank_id} has batches in its history, so it can't be deleted."
    if _count(session, models.Decision.tank_id, tank_id):
        return f"{tank_id} has decisions in its history, so it can't be deleted."
    if _count(session, models.WaterReading.tank_id, tank_id):
        return f"{tank_id} has water readings in its history, so it can't be deleted."
    return None


def room_blocker(session: Session, room_id: str) -> str | None:
    tanks = session.exec(select(models.Tank.id).where(models.Tank.room_id == room_id).order_by(models.Tank.id)).all()
    if tanks:
        one = len(tanks) == 1
        return f"{join_names(tanks)} {'is' if one else 'are'} in this room. Move or delete {'it' if one else 'them'} first."
    return None


def line_blocker(session: Session, line_id: str) -> str | None:
    tanks = session.exec(select(models.Tank.id).where(models.Tank.line_id == line_id).order_by(models.Tank.id)).all()
    if tanks:
        return f"This line feeds {join_names(tanks)}. Move {'it' if len(tanks) == 1 else 'them'} to another line first."
    if _count(session, models.Decision.line_id, line_id):
        return "This line has decisions in its history, so it can't be deleted."
    if _count(session, models.WaterReading.line_id, line_id):
        return "This line has water readings in its history, so it can't be deleted."
    return None


def setup_view(session: Session) -> dict:
    hatchery = session.get(models.Hatchery, 1)
    tanks = list(session.exec(select(models.Tank).order_by(models.Tank.id)))
    return {
        "hatchery": {
            "name": hatchery.name,
            "user_name": hatchery.user_name,
            "user_initials": hatchery.user_initials,
            "user_role": hatchery.user_role,
            "is_example": hatchery.is_example,
        } if hatchery else None,
        "rooms": [
            {
                "id": room.id, "name": room.name, "kind": room.kind, "caption": room.caption,
                "tank_ids": [t.id for t in tanks if t.room_id == room.id],
                "delete_blocker": room_blocker(session, room.id),
            }
            for room in session.exec(select(models.Room).order_by(models.Room.id))
        ],
        "lines": [
            {
                "id": line.id, "name": line.name,
                "tank_ids": [t.id for t in tanks if t.line_id == line.id],
                "delete_blocker": line_blocker(session, line.id),
            }
            for line in session.exec(select(models.Line).order_by(models.Line.id))
        ],
        "tanks": [
            {
                "id": tank.id, "room_id": tank.room_id, "line_id": tank.line_id, "volume_l": tank.volume_l,
                "status": tank.status, "on_plan": tank.geom is not None, "is_example": tank.is_example,
                "delete_blocker": tank_blocker(session, tank.id),
            }
            for tank in tanks
        ],
        "consent": consent_view(session),
    }
