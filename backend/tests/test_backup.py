"""A backup holds a working copy of the database and every saved photo."""
from __future__ import annotations

import sqlite3
import tarfile
from contextlib import closing

from app import config, db
from app.backup import write_backup


def test_backup_has_the_database_and_photos(tmp_path):
    db.init_db()
    photo = config.photos_dir() / "backup-test" / "p1.jpg"
    photo.parent.mkdir(parents=True, exist_ok=True)
    photo.write_bytes(b"\xff\xd8\xff\xd9")

    out = write_backup(tmp_path / "out" / "thetis.tar.gz")

    with tarfile.open(out) as archive:
        names = archive.getnames()
        archive.extractall(tmp_path / "restored", filter="data")
    assert "thetis.db" in names and "photos/backup-test/p1.jpg" in names
    assert not any(name.startswith("uploads") or name == "session.key" for name in names)
    assert (tmp_path / "restored" / "photos" / "backup-test" / "p1.jpg").read_bytes() == b"\xff\xd8\xff\xd9"
    with closing(sqlite3.connect(tmp_path / "restored" / "thetis.db")) as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copy.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0] > 0
