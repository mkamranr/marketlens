"""LangGraph checkpointer for the configured database (resumable research runs)."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver

from app.core.config import get_settings


@contextmanager
def open_checkpointer() -> Iterator[BaseCheckpointSaver]:
    url = get_settings().database_url
    if url.startswith("sqlite"):
        from langgraph.checkpoint.sqlite import SqliteSaver

        db_path = url.split("///", 1)[1] if "///" in url else ":memory:"
        target = ":memory:" if db_path in ("", ":memory:") else str(Path(db_path).with_suffix(".checkpoints.sqlite"))
        conn = sqlite3.connect(target, check_same_thread=False)
        try:
            yield SqliteSaver(conn)
        finally:
            conn.close()
    else:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        conninfo = url.replace("postgresql+psycopg://", "postgresql://", 1)
        with ConnectionPool(conninfo, max_size=4, open=True,
                            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}) as pool:
            saver = PostgresSaver(pool)
            saver.setup()
            yield saver
