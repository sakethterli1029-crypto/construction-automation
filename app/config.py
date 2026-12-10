"""Runtime configuration loaded exclusively from .env (CLAUDE.md Security Lock #2)."""
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)


def get_database_url(required: bool = True) -> Optional[str]:
    """Raw libpq-style URL (postgresql://...) for psycopg."""
    url = os.getenv("DATABASE_URL", "").strip()
    if not url and required:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    return url or None


def get_sqlalchemy_url() -> str:
    """Same URL, rewritten for SQLAlchemy's psycopg (v3) dialect."""
    url = get_database_url()
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def get_app_env() -> str:
    return os.getenv("APP_ENV", "").strip().lower()
