"""Back up the database and the saved photos to one .tar.gz (`python -m app.backup [out.tar.gz]`).

The database is copied with SQLite's online backup, so the app can keep running. Uploads waiting to be
saved are temporary and left out, and so is the session key: without it everyone signs in again.
"""
from __future__ import annotations

import sqlite3
import sys
import tarfile
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from app import config


def write_backup(out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = Path(tmp) / "thetis.db"
        with closing(sqlite3.connect(config.db_path())) as source, closing(sqlite3.connect(db_copy)) as target:
            source.backup(target)
        with tarfile.open(out, "w:gz") as archive:
            archive.add(db_copy, arcname="thetis.db")
            if config.photos_dir().is_dir():
                archive.add(config.photos_dir(), arcname="photos")
    return out


def main() -> None:
    default = config.data_dir() / "backups" / f"thetis-{datetime.now():%Y%m%d-%H%M}.tar.gz"
    print(write_backup(Path(sys.argv[1]) if len(sys.argv) > 1 else default))


if __name__ == "__main__":
    main()
