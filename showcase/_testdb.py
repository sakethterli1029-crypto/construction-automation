"""Shared guard for the showcase scripts: they may only ever talk to TEST_DATABASE_URL, never DATABASE_URL.

Importing this module BEFORE anything from `app` points the process-wide DATABASE_URL at the test database (the same
approach tests/conftest.py uses), so alembic, the app and the gate checkpointer all hit it.
"""
import os
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._dbguard import resolve_test_database_url  # noqa: E402

url, problem = resolve_test_database_url(os.environ, dotenv_values(ROOT / ".env"))
if problem:
    raise SystemExit(f"showcase refused to start: {problem}")
os.environ["DATABASE_URL"] = url          # app.config reads this; the real DATABASE_URL is never used
os.environ.setdefault("APP_ENV", "dev")
TEST_DATABASE_URL = url
