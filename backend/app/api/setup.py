"""Set up the hatchery: its details, rooms, seawater lines and tanks, and the data-sharing consent."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import Session

from app import models
from app.db import get_session
from app.services import consent
from app.services import setup as service

router = APIRouter(prefix="/api/setup", tags=["setup"])

# Ids appear in addresses and texts, so they stay short and plain. Texts say "Line 2" from the id "L2".
Code = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=12,
                                        pattern=r"^[A-Za-z0-9][A-Za-z0-9-]*$")]
LineCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[Ll][1-9][0-9]{0,2}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Caption = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]


@router.get("")
def get_setup(session: Session = Depends(get_session)) -> dict:
    return service.setup_view(session)


class HatcheryBody(BaseModel):
    name: Name
    user_name: Name
    user_initials: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=3)] = ""
    user_role: Name


@router.put("/hatchery")
def save_hatchery(body: HatcheryBody, session: Session = Depends(get_session)) -> dict:
    fields = {
        "name": body.name, "user_name": body.user_name, "user_role": body.user_role,
        "user_initials": body.user_initials or service.initials_of(body.user_name),
        "is_example": False,  # a person has made these details their own
    }
    hatchery = session.get(models.Hatchery, 1)
    if hatchery is None:
        hatchery = models.Hatchery(id=1, **fields)
    else:
        hatchery.sqlmodel_update(fields)
    session.add(hatchery)
    session.commit()
    return service.setup_view(session)["hatchery"]


class RoomFields(BaseModel):
    name: Name
    kind: Literal["larval", "setting"] = "larval"
    caption: Caption | None = None


class NewRoom(RoomFields):
    id: Code


def _room_view(room: models.Room) -> dict:
    return {"id": room.id, "name": room.name, "kind": room.kind, "caption": room.caption}


@router.post("/rooms", status_code=201)
def create_room(body: NewRoom, session: Session = Depends(get_session)) -> dict:
    if session.get(models.Room, body.id) is not None:
        raise HTTPException(409, f"There's already a room with the id {body.id}.")
    room = models.Room(id=body.id, name=body.name, kind=body.kind, caption=body.caption or None)
    session.add(room)
    session.commit()
    return _room_view(room)


@router.put("/rooms/{room_id}")
def edit_room(room_id: str, body: RoomFields, session: Session = Depends(get_session)) -> dict:
    room = session.get(models.Room, room_id)
    if room is None:
        raise HTTPException(404, f"No room with the id {room_id}")
    room.name, room.kind, room.caption = body.name, body.kind, body.caption or None
    session.add(room)
    session.commit()
    return _room_view(room)


@router.delete("/rooms/{room_id}", status_code=204)
def delete_room(room_id: str, session: Session = Depends(get_session)) -> Response:
    room = session.get(models.Room, room_id)
    if room is None:
        raise HTTPException(404, f"No room with the id {room_id}")
    blocker = service.room_blocker(session, room_id)
    if blocker:
        raise HTTPException(409, blocker)
    session.delete(room)
    session.commit()
    return Response(status_code=204)


class LineFields(BaseModel):
    name: Name


class NewLine(LineFields):
    id: LineCode


@router.post("/lines", status_code=201)
def create_line(body: NewLine, session: Session = Depends(get_session)) -> dict:
    if session.get(models.Line, body.id) is not None:
        raise HTTPException(409, f"There's already a line with the id {body.id}.")
    line = models.Line(id=body.id, name=body.name)
    session.add(line)
    session.commit()
    return {"id": line.id, "name": line.name}


@router.put("/lines/{line_id}")
def edit_line(line_id: str, body: LineFields, session: Session = Depends(get_session)) -> dict:
    line = session.get(models.Line, line_id)
    if line is None:
        raise HTTPException(404, f"No line with the id {line_id}")
    line.name = body.name
    session.add(line)
    session.commit()
    return {"id": line.id, "name": line.name}


@router.delete("/lines/{line_id}", status_code=204)
def delete_line(line_id: str, session: Session = Depends(get_session)) -> Response:
    line = session.get(models.Line, line_id)
    if line is None:
        raise HTTPException(404, f"No line with the id {line_id}")
    blocker = service.line_blocker(session, line_id)
    if blocker:
        raise HTTPException(409, blocker)
    session.delete(line)
    session.commit()
    return Response(status_code=204)


class TankFields(BaseModel):
    room_id: str
    line_id: str | None = None
    volume_l: float = Field(gt=0, le=1_000_000)


class NewTank(TankFields):
    id: Code


def _check_places(session: Session, body: TankFields) -> None:
    if session.get(models.Room, body.room_id) is None:
        raise HTTPException(422, f"No room with the id {body.room_id}.")
    if body.line_id is not None and session.get(models.Line, body.line_id) is None:
        raise HTTPException(422, f"No line with the id {body.line_id}.")


def _tank_view(tank: models.Tank) -> dict:
    return {"id": tank.id, "room_id": tank.room_id, "line_id": tank.line_id, "volume_l": tank.volume_l,
            "status": tank.status, "on_plan": tank.geom is not None}


@router.post("/tanks", status_code=201)
def create_tank(body: NewTank, session: Session = Depends(get_session)) -> dict:
    if session.get(models.Tank, body.id) is not None:
        raise HTTPException(409, f"There's already a tank called {body.id}.")
    _check_places(session, body)
    tank = models.Tank(id=body.id, room_id=body.room_id, line_id=body.line_id, volume_l=body.volume_l)
    session.add(tank)
    session.commit()
    return _tank_view(tank)


@router.put("/tanks/{tank_id}")
def edit_tank(tank_id: str, body: TankFields, session: Session = Depends(get_session)) -> dict:
    tank = session.get(models.Tank, tank_id)
    if tank is None:
        raise HTTPException(404, f"No tank called {tank_id}")
    _check_places(session, body)
    tank.room_id, tank.line_id, tank.volume_l = body.room_id, body.line_id, body.volume_l
    session.add(tank)
    session.commit()
    return _tank_view(tank)


@router.delete("/tanks/{tank_id}", status_code=204)
def delete_tank(tank_id: str, session: Session = Depends(get_session)) -> Response:
    tank = session.get(models.Tank, tank_id)
    if tank is None:
        raise HTTPException(404, f"No tank called {tank_id}")
    blocker = service.tank_blocker(session, tank_id)
    if blocker:
        raise HTTPException(409, blocker)
    session.delete(tank)
    session.commit()
    return Response(status_code=204)


class ConsentBody(BaseModel):
    on: bool


@router.put("/consent")
def set_consent(body: ConsentBody, session: Session = Depends(get_session)) -> dict:
    try:
        return consent.set_consent(session, body.on)
    except consent.ConsentError as error:
        raise HTTPException(409, str(error)) from None
