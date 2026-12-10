"""Alembic environment.

Online mode connects with DATABASE_URL from .env. Offline mode
(`alembic upgrade head --sql`) needs no connection and is used to regenerate
db/schema.sql.
"""
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import get_sqlalchemy_url  # noqa: E402

target_metadata = None  # hand-written SQL migrations; autogenerate is not used


def run_migrations_offline() -> None:
    context.configure(
        dialect_name="postgresql",
        literal_binds=True,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(
        get_sqlalchemy_url(),
        poolclass=pool.NullPool,
        # Safe behind Supabase poolers (no server-side prepared statements).
        connect_args={"prepare_threshold": None},
    )
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
