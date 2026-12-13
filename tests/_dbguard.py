"""Safety guard for database tests (they run `alembic downgrade base` -> upgrade -> seed, i.e. they WIPE the database).

Rule: the test suite only ever talks to TEST_DATABASE_URL. DATABASE_URL (the working dev / live database) is never used
by pytest. A missing TEST_DATABASE_URL, or one that points at the same database as DATABASE_URL, stops DB tests.
"""
from typing import Mapping, Optional, Tuple
from urllib.parse import urlsplit


def _identity(url: str) -> Tuple[str, int, str, str]:
    """(host, port, database, user) with Supabase pooler user suffixes (user.project_ref) kept: two URLs that
    differ in any of these are different databases."""
    p = urlsplit(url)
    return (p.hostname or "").lower(), p.port or 5432, p.path.lstrip("/"), p.username or ""


def same_database(a: str, b: str) -> bool:
    return _identity(a) == _identity(b)


def resolve_test_database_url(env: Mapping[str, str], dotenv: Mapping[str, Optional[str]]) -> Tuple[Optional[str], Optional[str]]:
    """Returns (test_url, problem). `problem` is a human message when DB tests must not run."""
    test_url = (env.get("TEST_DATABASE_URL") or dotenv.get("TEST_DATABASE_URL") or "").strip()
    if not test_url:
        return None, ("TEST_DATABASE_URL is not set. Database tests wipe and re-seed their database, so pytest refuses "
                      "to use DATABASE_URL. Point TEST_DATABASE_URL at a separate, disposable Postgres / Supabase "
                      "project (see .env.example).")
    working = [u.strip() for u in (env.get("DATABASE_URL"), dotenv.get("DATABASE_URL")) if u and u.strip()]
    for url in working:
        if same_database(test_url, url):
            return None, "TEST_DATABASE_URL points at the same database as DATABASE_URL; refusing to wipe it."
    return test_url, None
