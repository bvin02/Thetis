"""The hatchery settings a person may change: the counting chamber, microscope presets, and whether doses show."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session

from app import models
from app.db import get_session
from app.services import settings as service
from app.services.world import settings_for

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings(session: Session = Depends(get_session)) -> dict:
    return service.settings_view(settings_for(session.get(models.Hatchery, 1)))


class SettingsBody(BaseModel):
    show_doses: bool | None = None
    show_pathogen_patterns: bool | None = None
    grid_square_um: float | None = Field(default=None, gt=0, le=10000)
    chamber_depth_mm: float | None = Field(default=None, gt=0, le=10)


@router.patch("")
def update_settings(body: SettingsBody, session: Session = Depends(get_session)) -> dict:
    try:
        return service.update_settings(session, body.model_dump(exclude_none=True))
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


class PresetBody(BaseModel):
    um_per_px: float = Field(gt=0, lt=1000)


@router.put("/presets/{name}")
def save_preset(name: str, body: PresetBody, session: Session = Depends(get_session)) -> dict:
    try:
        return service.save_preset(session, name, body.um_per_px)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


@router.delete("/presets/{name}")
def delete_preset(name: str, session: Session = Depends(get_session)) -> dict:
    try:
        return service.delete_preset(session, name)
    except KeyError:
        raise HTTPException(404, f"No preset called {name}") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
