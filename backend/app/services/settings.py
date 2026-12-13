"""The hatchery settings a person may change from the app: the counting chamber, microscope presets and doses."""
from __future__ import annotations

from sqlmodel import Session

from app import config, models
from app.services.world import settings_for


def preset_list(cfg: dict) -> list[dict]:
    presets = cfg.get("microscope_presets") or {}
    return [{"name": name, "um_per_px": float(presets[name])} for name in sorted(presets, key=str.casefold)]


def settings_view(cfg: dict) -> dict:
    return {
        "show_doses": bool(cfg["show_doses"]),
        "show_pathogen_patterns": bool(cfg["show_pathogen_patterns"]),
        "grid_square_um": float(cfg["grid_square_um"]),
        "chamber_depth_mm": float(cfg["chamber_depth_mm"]),
        "microscope_presets": preset_list(cfg),
    }


def _hatchery(session: Session) -> models.Hatchery:
    hatchery = session.get(models.Hatchery, 1)
    if hatchery is None:
        raise ValueError("No hatchery set up yet.")
    return hatchery


def _save(session: Session, hatchery: models.Hatchery, settings: dict) -> dict:
    hatchery.settings = settings  # a new object, so the JSON column notices the change
    session.add(hatchery)
    session.commit()
    return settings_view(settings_for(hatchery))


def update_settings(session: Session, changes: dict) -> dict:
    hatchery = _hatchery(session)
    return _save(session, hatchery, {**(hatchery.settings or {}), **changes})


def save_preset(session: Session, name: str, um_per_px: float) -> dict:
    """Add a preset, or replace the one with this name."""
    name = name.strip()
    if not name or len(name) > config.PRESET_NAME_MAX_CHARS:
        raise ValueError(f"A preset needs a name of 1 to {config.PRESET_NAME_MAX_CHARS} characters.")
    hatchery = _hatchery(session)
    settings = dict(hatchery.settings or {})
    settings["microscope_presets"] = {**(settings.get("microscope_presets") or {}), name: um_per_px}
    return _save(session, hatchery, settings)


def delete_preset(session: Session, name: str) -> dict:
    hatchery = _hatchery(session)
    settings = dict(hatchery.settings or {})
    presets = dict(settings.get("microscope_presets") or {})
    if presets.pop(name, None) is None:
        raise KeyError(name)
    settings["microscope_presets"] = presets
    return _save(session, hatchery, settings)
