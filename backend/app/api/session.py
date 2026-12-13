"""Sign in with the pilot's access code. With no code set the app is open and these say so."""
from __future__ import annotations

import math

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app import config
from app.services import access

router = APIRouter(prefix="/api", tags=["session"])


class SignIn(BaseModel):
    code: str = Field(max_length=config.SIGN_IN_CODE_MAX_CHARS)


def _signed_in(connection: HTTPConnection) -> bool:
    return access.token_valid(connection.cookies.get(config.SESSION_COOKIE, ""))


def _state(signed_in: bool) -> dict:
    required = access.required()
    return {"required": required, "signed_in": signed_in or not required}


@router.get("/session")
def get_session(request: Request) -> dict:
    return _state(_signed_in(request))


@router.post("/session")
def sign_in(body: SignIn, request: Request, response: Response) -> dict:
    if not access.required():
        return _state(True)
    client = request.client.host if request.client else "unknown"
    wait_s = access.retry_after_s(client)
    if wait_s:
        minutes = math.ceil(wait_s / 60)
        raise HTTPException(
            429, f"Too many wrong codes. Try again in {minutes} {'minute' if minutes == 1 else 'minutes'}.",
            headers={"Retry-After": str(wait_s)},
        )
    if not access.code_matches(body.code):
        access.record_failure(client)
        raise HTTPException(401, "That access code isn't right.")
    response.set_cookie(
        config.SESSION_COOKIE, access.new_token(), max_age=config.SESSION_MAX_AGE_S,
        httponly=True, samesite="lax", secure=request.url.scheme == "https",
    )
    return _state(True)


@router.delete("/session")
def sign_out(request: Request, response: Response) -> dict:
    response.delete_cookie(config.SESSION_COOKIE, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return _state(False)


class AccessGate:
    """While an access code is set, answers 401 to an /api request without a valid session, photo files included."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and access.gated(scope["path"]) and not _signed_in(HTTPConnection(scope)):
            await JSONResponse({"detail": "Sign in with the access code."}, status_code=401)(scope, receive, send)
            return
        await self.app(scope, receive, send)
