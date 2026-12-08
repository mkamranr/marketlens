import sqlite3

from app.scripts.backup_sqlite import backup, restore


def test_sqlite_backup_round_trip(tmp_path):
    db = tmp_path / "app.db"
    with sqlite3.connect(db) as c:
        c.execute("create table t (v text)")
        c.execute("insert into t values ('before')")
    with sqlite3.connect(db.with_suffix(".checkpoints.sqlite")) as c:
        c.execute("create table cp (v text)")
        c.execute("insert into cp values ('step-1')")

    snap = backup(tmp_path / "backups", db)
    assert snap.exists() and snap.with_suffix(".checkpoints.sqlite").exists()

    with sqlite3.connect(db) as c:  # data changes (or is lost) after the backup
        c.execute("delete from t")
        c.execute("insert into t values ('after')")
    restore(snap, db)
    with sqlite3.connect(db) as c:
        assert c.execute("select v from t").fetchall() == [("before",)]
    with sqlite3.connect(db.with_suffix(".checkpoints.sqlite")) as c:
        assert c.execute("select v from cp").fetchall() == [("step-1",)]
