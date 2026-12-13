"""FastAPI app: routers under /api, saved photos at /api/files, and the built frontend when there is one."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.convertors import PathConvertor, register_url_convertor

from app import config, db
from app.api import advisor, checks, claude, decisions, floor, photos, runs, session, settings, setup, tanks, water
from app.services.uploads import clean_old_uploads


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init_db()
    clean_old_uploads()
    yield


app = FastAPI(title="Thetis", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
app.add_middleware(session.AccessGate)

health = APIRouter(prefix="/api")


@health.get("/health")
def get_health() -> dict:
    return {"ok": True}


app.include_router(health)
app.include_router(session.router)
app.include_router(floor.router)
app.include_router(advisor.router)
app.include_router(tanks.router)
app.include_router(decisions.router)
app.include_router(checks.router)
app.include_router(claude.router)
app.include_router(photos.router)
app.include_router(setup.router)
app.include_router(settings.router)
app.include_router(water.router)
app.include_router(runs.router)

# Only photo folders are served. The database in the same data folder is not.
config.photos_dir().mkdir(parents=True, exist_ok=True)
config.uploads_dir().mkdir(parents=True, exist_ok=True)
app.mount("/api/files/photos", StaticFiles(directory=config.photos_dir(), check_dir=False), name="photos")
app.mount("/api/files/uploads", StaticFiles(directory=config.uploads_dir(), check_dir=False), name="uploads")



class PagePath(PathConvertor):
    """Any path outside /api, so an unknown API path still answers 404, or 405 for the wrong method, as before."""

    regex = r"(?!api(?:/|$)).*"


register_url_convertor("page", PagePath())


@app.get("/{path:page}", include_in_schema=False)
def get_frontend(path: str) -> FileResponse:
    """The built frontend: a file from frontend/dist, or index.html for a client route such as /tanks/T-03."""
    dist = config.frontend_dist().resolve()
    file = (dist / path).resolve()
    if path and file.is_file() and file.is_relative_to(dist):
        immutable = path.startswith("assets/")  # Vite puts a content hash in these names
        return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache"})
    if path.startswith("assets/") or not (dist / "index.html").is_file():
        raise HTTPException(404, "Not Found")
    return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
