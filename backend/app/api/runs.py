"""Run records: past-season import, each run's record, algae fed and lab results, and the good-versus-bad comparison."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlmodel import Session

from app import config, models
from app.db import get_session
from app.services import run_import, run_records

router = APIRouter(prefix="/api/runs", tags=["runs"])


def _read(file: UploadFile) -> bytes:
    data = file.file.read(config.RUN_SHEET_MAX_BYTES + 1)
    if len(data) > config.RUN_SHEET_MAX_BYTES:
        raise HTTPException(413, f"That file is larger than {config.RUN_SHEET_MAX_BYTES // (1024 * 1024)} MB.")
    return data


@router.get("")
def list_runs(session: Session = Depends(get_session)) -> dict:
    return {"runs": run_records.list_runs(session)}


@router.get("/compare")
def compare_runs(session: Session = Depends(get_session)) -> dict:
    return run_records.comparison_view(session)


@router.post("/preview")
def preview_sheet(file: UploadFile = File(...), create_tanks: bool = Form(default=True), sheet: str | None = Form(default=None),
                  date_order: str | None = Form(default=None), session: Session = Depends(get_session)) -> dict:
    try:
        return run_import.preview(session, _read(file), create_tanks=create_tanks, filename=file.filename,
                                  sheet=sheet or None, date_order=date_order or None)
    except run_import.RunSheetError as error:
        raise HTTPException(422, str(error)) from None


@router.post("/import")
def import_sheet(file: UploadFile = File(...), create_tanks: bool = Form(default=True), sheet: str | None = Form(default=None),
                 date_order: str | None = Form(default=None), session: Session = Depends(get_session)) -> dict:
    """Reads the file again rather than trusting a preview held somewhere: what's saved is what this file says."""
    try:
        return run_import.commit(session, _read(file), file.filename, create_tanks=create_tanks, sheet=sheet or None,
                                 date_order=date_order or None)
    except run_import.RunSheetError as error:
        raise HTTPException(422, str(error)) from None


@router.get("/imports")
def list_imports(session: Session = Depends(get_session)) -> dict:
    return {"imports": run_import.imports_view(session)}


@router.delete("/imports/{import_id}", status_code=204)
def undo_import(import_id: int, session: Session = Depends(get_session)) -> Response:
    if not run_import.undo_import(session, import_id):
        raise HTTPException(404, "No such import")
    return Response(status_code=204)


@router.get("/{run_id}")
def get_run(run_id: int, session: Session = Depends(get_session)) -> dict:
    try:
        return run_records.run_detail(session, run_id)
    except KeyError:
        raise HTTPException(404, "No such run") from None


class FeedBody(BaseModel):
    fed_on: date | None = None
    species_or_strain: str = Field(min_length=1, max_length=80)
    culture_batch: str | None = Field(default=None, max_length=80)
    amount: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=500)


class LabBody(BaseModel):
    sampled_on: date
    test: str = Field(min_length=1, max_length=80)
    result: str = Field(min_length=1, max_length=200)
    lab: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=500)


@router.post("/{run_id}/algae", status_code=201)
def add_feed(run_id: int, body: FeedBody, session: Session = Depends(get_session)) -> dict:
    try:
        return run_records.add_feed(session, run_id, **body.model_dump())
    except KeyError:
        raise HTTPException(404, "No such run") from None
    except run_records.RunError as error:
        raise HTTPException(422, str(error)) from None


@router.delete("/{run_id}/algae/{feed_id}", status_code=204)
def delete_feed(run_id: int, feed_id: int, session: Session = Depends(get_session)) -> Response:
    if not run_records.delete_row(session, models.AlgaeFeed, run_id, feed_id):
        raise HTTPException(404, "No such feeding")
    return Response(status_code=204)


@router.post("/{run_id}/labs", status_code=201)
def add_lab(run_id: int, body: LabBody, session: Session = Depends(get_session)) -> dict:
    try:
        return run_records.add_lab(session, run_id, **body.model_dump())
    except KeyError:
        raise HTTPException(404, "No such run") from None
    except run_records.RunError as error:
        raise HTTPException(422, str(error)) from None


@router.delete("/{run_id}/labs/{lab_id}", status_code=204)
def delete_lab(run_id: int, lab_id: int, session: Session = Depends(get_session)) -> Response:
    if not run_records.delete_row(session, models.LabResult, run_id, lab_id):
        raise HTTPException(404, "No such lab result")
    return Response(status_code=204)
