"""The water log: import a hatchery's log as CSV or .xlsx (preview first, then import), add a reading, undo an import."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import Session

from app import config
from app.api.checks import water_field
from app.db import get_session
from app.services import water_log as service

router = APIRouter(prefix="/api/water", tags=["water"])

EXTRA_MAX_KEYS = 20


def _read(file: UploadFile) -> bytes:
    data = file.file.read(config.WATER_LOG_MAX_BYTES + 1)
    if len(data) > config.WATER_LOG_MAX_BYTES:
        raise HTTPException(413, f"That file is larger than {config.WATER_LOG_MAX_BYTES // (1024 * 1024)} MB.")
    return data


# Sync handlers: FastAPI runs them in a worker thread, so reading a long log doesn't hold up other requests
@router.post("/preview")
def preview_log(file: UploadFile = File(...), tank_id: str | None = Form(default=None), line_id: str | None = Form(default=None),
                sheet: str | None = Form(default=None), date_order: str | None = Form(default=None),
                session: Session = Depends(get_session)) -> dict:
    try:
        return service.preview(session, _read(file), tank_id=tank_id or None, line_id=line_id or None,
                               filename=file.filename, sheet=sheet or None, date_order=date_order or None)
    except service.WaterLogError as error:
        raise HTTPException(422, str(error)) from None


@router.post("/import")
def import_log(file: UploadFile = File(...), tank_id: str | None = Form(default=None), line_id: str | None = Form(default=None),
               sheet: str | None = Form(default=None), date_order: str | None = Form(default=None),
               session: Session = Depends(get_session)) -> dict:
    """Reads the file again rather than trusting a preview held somewhere: what's saved is what this file says."""
    try:
        return service.commit(session, _read(file), file.filename, tank_id=tank_id or None, line_id=line_id or None,
                              sheet=sheet or None, date_order=date_order or None)
    except service.WaterLogError as error:
        raise HTTPException(422, str(error)) from None


class ManualReading(BaseModel):
    tank_id: str | None = None
    line_id: str | None = None
    measured_at: datetime | None = None
    temp_c: float | None = water_field("temp_c")
    salinity_ppt: float | None = water_field("salinity_ppt")
    ph: float | None = water_field("ph")
    omega_arag: float | None = water_field("omega_arag")
    do_mgl: float | None = water_field("do_mgl")
    alkalinity_umol_kg: float | None = water_field("alkalinity_umol_kg")
    extra: dict[str, float] = Field(default_factory=dict, max_length=EXTRA_MAX_KEYS)


@router.post("/readings", status_code=201)
def add_reading(body: ManualReading, session: Session = Depends(get_session)) -> dict:
    values = body.model_dump(include=set(service.VALUE_KEYS))
    try:
        return service.add_reading(session, tank_id=body.tank_id, line_id=body.line_id, measured_at=body.measured_at,
                                   values=values, extra=body.extra)
    except service.WaterLogError as error:
        raise HTTPException(422, str(error)) from None


@router.get("/readings")
def list_readings(
    tank_id: str | None = Query(default=None),
    line_id: str | None = Query(default=None),
    since: datetime | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    session: Session = Depends(get_session),
) -> dict:
    try:
        return {"readings": service.list_readings(session, tank_id=tank_id, line_id=line_id, since=since, limit=limit)}
    except service.WaterLogError as error:
        raise HTTPException(404, str(error)) from None


@router.get("/imports")
def list_imports(session: Session = Depends(get_session)) -> dict:
    return {"imports": service.imports_view(session)}


@router.delete("/imports/{import_id}", status_code=204)
def undo_import(import_id: int, session: Session = Depends(get_session)) -> Response:
    if not service.undo_import(session, import_id):
        raise HTTPException(404, "No such import")
    return Response(status_code=204)
