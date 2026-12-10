"""Shared pytest fixtures.

DB tests RESET the target database (alembic downgrade base -> upgrade head ->
seed). They run only when APP_ENV=dev, so they can never touch staging or
production. Non-DB tests (models, engine helpers, fixture determinism) always run.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_app_env, get_database_url  # noqa: E402
from scripts.generate_fake_project import USER_IDS  # noqa: E402


@pytest.fixture(scope="session")
def db_url():
    if get_app_env() != "dev":
        pytest.skip("APP_ENV is not 'dev': database tests (which reset the DB) are skipped")
    url = get_database_url(required=False)
    if not url:
        pytest.skip("DATABASE_URL is not set")
    return url


@pytest.fixture(scope="session")
def seeded_db(db_url):
    import psycopg
    from alembic import command
    from alembic.config import Config

    from scripts.generate_fake_project import seed_database

    cfg = Config(str(ROOT / "alembic.ini"))
    command.downgrade(cfg, "base")   # also proves every downgrade works
    command.upgrade(cfg, "head")
    with psycopg.connect(db_url, prepare_threshold=None) as conn:
        seed_database(conn)
        conn.commit()
    return db_url


@pytest.fixture
def conn(seeded_db):
    """A connection inside an open transaction that is ALWAYS rolled back,
    so `conn.transaction()` blocks are savepoints and nothing persists."""
    import psycopg

    c = psycopg.connect(seeded_db, prepare_threshold=None)
    c.execute("SELECT 1")
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def act_as(conn, user_key: str) -> None:
    """Impersonate a seeded user exactly as Supabase PostgREST would."""
    conn.execute("SET LOCAL ROLE authenticated")
    claims = json.dumps({"sub": str(USER_IDS[user_key]), "role": "authenticated"})
    conn.execute("SELECT set_config('request.jwt.claims', %s, true)", (claims,))


def act_as_owner(conn) -> None:
    conn.execute("RESET ROLE")
