"""The hatchery's data-sharing consent: whether Thetis may train its larva-detection model on its photos."""
from __future__ import annotations

from datetime import datetime

from sqlmodel import Session, select

from app import models
from app.rules.text import fmt_when

# A new wording needs a new version, so each record shows exactly what was agreed to.
CONSENT_TEXT_VERSION = "1"
CONSENT_TEXT = (
    "Photos and corrections stay private to this hatchery unless this is on. When it is on, Thetis may use the "
    "photos you save, with your technicians' corrections, to train its larva-detection model. They are never shared "
    "with other hatcheries. Turning it off stops any further use; photos saved while it is off are never used."
)


class ConsentError(ValueError):
    """The request can't change consent as it stands. Becomes a 409 with this message."""


def current(session: Session) -> models.DataConsent | None:
    """The consent in force, or None when sharing is off."""
    return session.exec(
        select(models.DataConsent)
        .where(models.DataConsent.withdrawn_at == None)  # noqa: E711
        .order_by(models.DataConsent.id.desc())
    ).first()


def _latest(session: Session) -> models.DataConsent | None:
    return session.exec(select(models.DataConsent).order_by(models.DataConsent.id.desc())).first()


def consent_view(session: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    latest = _latest(session)
    on = latest is not None and latest.withdrawn_at is None
    if latest is None:
        status = "Never turned on"
    elif on:
        status = f"Agreed by {latest.agreed_by} · {fmt_when(latest.agreed_at, now)} · wording v{latest.text_version}"
    else:
        status = f"Turned off by {latest.withdrawn_by} · {fmt_when(latest.withdrawn_at, now)}"
    return {
        "on": on,
        "text": CONSENT_TEXT,
        "text_version": CONSENT_TEXT_VERSION,
        "status_text": status,
        "agreed_by": latest.agreed_by if latest else None,
        "agreed_at": latest.agreed_at.isoformat() if latest else None,
        "agreed_version": latest.text_version if latest else None,
        "withdrawn_by": latest.withdrawn_by if latest else None,
        "withdrawn_at": latest.withdrawn_at.isoformat() if latest and latest.withdrawn_at else None,
    }


def set_consent(session: Session, on: bool, now: datetime | None = None) -> dict:
    """Turn sharing on (a new record of who agreed, when, to which wording) or off (the record gets its end)."""
    now = now or datetime.now()
    hatchery = session.get(models.Hatchery, 1)
    if hatchery is None:
        raise ConsentError("Save the hatchery's details first, so the record shows who agreed.")
    active = current(session)
    if on and active is None:
        session.add(models.DataConsent(agreed_by=hatchery.user_name, agreed_at=now, text_version=CONSENT_TEXT_VERSION))
    elif not on and active is not None:
        active.withdrawn_by = hatchery.user_name
        active.withdrawn_at = now
        session.add(active)
    session.commit()
    return consent_view(session, now)
