"""psycopg connections for the backend (service credentials from DATABASE_URL).

Autocommit is on so every `with conn.transaction():` block is a real,
independently committed transaction.
"""
import json
from contextlib import contextmanager
from typing import Any, Iterator, List, Optional
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.config import get_database_url


@contextmanager
def connect(url: Optional[str] = None) -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(url or get_database_url(), prepare_threshold=None, autocommit=True)
    try:
        yield conn
    finally:
        conn.close()


def fetch_all(conn, query: str, params: Any = None) -> List[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)
        return cur.fetchall()


def fetch_one(conn, query: str, params: Any = None) -> Optional[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(query, params)
        return cur.fetchone()


def insert_model(conn, model) -> None:
    """Insert one validated TableModel row."""
    row = model.db_row()
    cols = list(row)
    stmt = sql.SQL("INSERT INTO public.{} ({}) VALUES ({})").format(
        sql.Identifier(model.TABLE), sql.SQL(", ").join(map(sql.Identifier, cols)),
        sql.SQL(", ").join(sql.Placeholder() * len(cols)))
    conn.execute(stmt, [row[c] for c in cols])


@contextmanager
def acting_as(conn, user_id: UUID) -> Iterator[None]:
    """Run statements as an authenticated user so Postgres RLS enforces their
    role and project membership. Must be used inside a transaction; if the block
    raises, the rollback restores the role."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE authenticated")
        claims = json.dumps({"sub": str(user_id), "role": "authenticated"})
        conn.execute("SELECT set_config('request.jwt.claims', %s, true)", (claims,))
        yield
        conn.execute("RESET ROLE")
        conn.execute("SELECT set_config('request.jwt.claims', '', true)")
