"""Back up or restore a SQLite development database (and its research checkpoint file).

    python -m app.scripts.backup_sqlite backup  [--out backups]
    python -m app.scripts.backup_sqlite restore backups/marketlens-YYYYmmdd-HHMMSS.db

Uses SQLite's online backup API, so it is safe while the app runs. Restore replaces the files and needs the app
stopped. For Postgres deployments use infra/scripts/backup.sh and restore.sh instead.
"""

import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import get_settings


def _db_path() -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///") or url.endswith(":memory:"):
        sys.exit("DATABASE_URL is not a SQLite file; use infra/scripts/backup.sh for Postgres")
    return Path(url.removeprefix("sqlite:///"))


def _checkpoints(db: Path) -> Path:
    return db.with_suffix(".checkpoints.sqlite")  # same naming as app.graphs.checkpoint


def _copy(src: Path, dst: Path) -> None:
    with sqlite3.connect(src) as s, sqlite3.connect(dst) as d:
        s.backup(d)
    with sqlite3.connect(dst) as d:
        if d.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"integrity check failed for {dst}")


def backup(out: Path, db: Path | None = None) -> Path:
    db = db or _db_path()
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"marketlens-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db"
    _copy(db, target)
    if _checkpoints(db).exists():
        _copy(_checkpoints(db), _checkpoints(target))
    return target


def restore(source: Path, db: Path | None = None) -> None:
    db = db or _db_path()
    if not source.exists():
        sys.exit(f"no such file: {source}")
    _copy(source, db)
    if _checkpoints(source).exists():
        _copy(_checkpoints(source), _checkpoints(db))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--out", type=Path, default=Path("backups"))
    r = sub.add_parser("restore")
    r.add_argument("file", type=Path)
    args = p.parse_args()
    if args.cmd == "backup":
        print(backup(args.out))
    else:
        restore(args.file)
        print("restored; start the app again")


if __name__ == "__main__":
    main()
