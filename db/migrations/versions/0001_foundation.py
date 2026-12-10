"""Foundation: private schema, immutability trigger function, alembic_version lock.

Revision ID: 0001
Revises:
Create Date: 2026-12-10
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

BLOCK_MUTATION_FN = r"""
CREATE OR REPLACE FUNCTION private.block_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  RAISE EXCEPTION USING
    ERRCODE = 'restrict_violation',
    MESSAGE = 'public.' || TG_TABLE_NAME || ' is an immutable Day-0 cutover anchor; '
              || TG_OP || ' is not allowed';
END
$fn$
"""


def upgrade() -> None:
    # `private` is not exposed through the Supabase Data API; RLS helpers live here.
    op.execute("CREATE SCHEMA IF NOT EXISTS private")
    op.execute("REVOKE ALL ON SCHEMA private FROM PUBLIC")
    op.execute(BLOCK_MUTATION_FN)
    op.execute("REVOKE ALL ON FUNCTION private.block_mutation() FROM PUBLIC")
    # Security Lock #1 covers every table, including Alembic's bookkeeping table.
    op.execute("ALTER TABLE public.alembic_version ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.alembic_version FROM PUBLIC, anon, authenticated")


def downgrade() -> None:
    # RLS on alembic_version is intentionally left enabled (fail-closed).
    op.execute("DROP FUNCTION IF EXISTS private.block_mutation()")
    op.execute("DROP SCHEMA IF EXISTS private")
