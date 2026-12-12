"""PostgresSaver on the Supabase Postgres DATABASE_URL.

The checkpoint tables live in the `langgraph` schema and are created by Alembic migration 0013, never at runtime
(setup() is not called). Each pooled connection sets search_path to that schema, which works through Supabase's
session pooler because it is a plain SET, not a startup option.
"""
from dataclasses import dataclass
from typing import Optional

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_database_url


@dataclass
class Checkpointer:
    saver: PostgresSaver
    pool: ConnectionPool

    def close(self) -> None:
        self.pool.close()


def _configure(conn) -> None:
    conn.execute("SET search_path TO langgraph")


def open_checkpointer(url: Optional[str] = None, max_size: int = 4) -> Checkpointer:
    pool = ConnectionPool(
        url or get_database_url(), min_size=1, max_size=max_size, open=True, configure=_configure,
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
    )
    return Checkpointer(PostgresSaver(pool), pool)
