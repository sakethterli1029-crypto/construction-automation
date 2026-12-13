"""The pytest safety guard: tests may only ever wipe TEST_DATABASE_URL, never the working DATABASE_URL."""
import os

from tests._dbguard import resolve_test_database_url, same_database

DEV = "postgresql://postgres.abcd:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require"
TEST = "postgresql://postgres.wxyz:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require"


def test_missing_test_url_is_refused():
    url, problem = resolve_test_database_url({"DATABASE_URL": DEV}, {})
    assert url is None and "TEST_DATABASE_URL is not set" in problem


def test_same_database_as_working_url_is_refused_from_env_or_dotenv():
    for env, dotenv in (({"DATABASE_URL": DEV, "TEST_DATABASE_URL": DEV}, {}),
                        ({"TEST_DATABASE_URL": DEV}, {"DATABASE_URL": DEV}),
                        ({}, {"DATABASE_URL": DEV, "TEST_DATABASE_URL": DEV + "&application_name=t"})):
        url, problem = resolve_test_database_url(env, dotenv)
        assert url is None and "same database" in problem


def test_a_different_database_is_accepted():
    assert resolve_test_database_url({"DATABASE_URL": DEV, "TEST_DATABASE_URL": TEST}, {}) == (TEST, None)
    assert resolve_test_database_url({}, {"DATABASE_URL": DEV, "TEST_DATABASE_URL": TEST}) == (TEST, None)


def test_pooler_user_suffix_distinguishes_projects():
    assert not same_database(DEV, TEST)
    assert same_database(DEV, DEV.replace("sslmode=require", "connect_timeout=5"))


def test_pytest_process_never_holds_the_working_database_url():
    """conftest replaced DATABASE_URL with TEST_DATABASE_URL (or blanked it): the working URL is unreachable."""
    from app.config import get_database_url
    from dotenv import dotenv_values
    from pathlib import Path
    working = (dotenv_values(Path(__file__).resolve().parents[1] / ".env").get("DATABASE_URL") or "").strip()
    current = get_database_url(required=False) or ""
    assert os.environ["DATABASE_URL"] == current
    assert not (working and current and same_database(working, current))
