"""SQLite engine and sessions. The database lives in the data folder."""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from app import config

_engine: Engine | None = None
_engine_path: str | None = None


def get_engine() -> Engine:
    """One engine per database path, created on first use."""
    global _engine, _engine_path
    path = str(config.db_path())
    if _engine is None or _engine_path != path:
        config.data_dir().mkdir(parents=True, exist_ok=True)
        _engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 30})
        _engine_path = path
    return _engine


# Columns added to tables that older databases already have. create_all makes missing tables but never alters an
# existing one, so init_db adds these with ALTER TABLE. Each must be nullable, so old rows read as NULL.
ADDED_COLUMNS: list[tuple[str, str, str]] = [
    ("photo", "consent_id", "INTEGER REFERENCES data_consent (id)"),
    ("batch", "broodstock_source", "VARCHAR"),
    ("batch", "set_count", "INTEGER"),
    ("batch", "result", "VARCHAR"),
    ("batch", "crash_day", "INTEGER"),
    ("batch", "extra", "JSON"),
    ("batch", "import_id", "INTEGER REFERENCES run_import (id)"),
    ("batch", "feeding_stopped_day", "INTEGER"),
    ("batch", "stalled_development", "BOOLEAN"),
    ("batch", "stalled_day", "INTEGER"),
    ("batch", "gutballs_seen", "BOOLEAN"),
    ("batch", "gutballs_day", "INTEGER"),
    ("algae_feed", "lipid_pct", "FLOAT"),
    ("algae_feed", "protein_pct", "FLOAT"),
    ("algae_feed", "carb_pct", "FLOAT"),
    ("lab_result", "test_kind", "VARCHAR"),
    ("lab_result", "count", "FLOAT"),
    ("lab_result", "count_unit", "VARCHAR"),
    ("lab_result", "count_bound", "VARCHAR"),
    ("lab_result", "count_flag", "VARCHAR"),
]


def init_db() -> None:
    from app import models  # noqa: F401  (registers the tables)

    engine = get_engine()
    SQLModel.metadata.create_all(engine)
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table, column, ddl in ADDED_COLUMNS:
            if column not in {c["name"] for c in inspector.get_columns(table)}:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def drop_hatchery_tables() -> None:
    """Drop everything except the Claude call log, which protects the credits: re-seeding must not forget
    what was already asked (a rehearsal gets the cached answer) or how many calls today has used."""
    from app import models

    keep = models.ClaudeCall.__table__
    tables = [t for t in SQLModel.metadata.sorted_tables if t is not keep]
    SQLModel.metadata.drop_all(get_engine(), tables=tables)


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
