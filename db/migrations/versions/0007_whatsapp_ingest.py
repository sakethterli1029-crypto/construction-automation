"""Slice 3 WhatsApp ingestion: idempotency log + private media bucket.

whatsapp_webhook_events.message_id (Meta wamid) is the PostgreSQL idempotency
key for every webhook delivery. It is a system log, not a project-scoped
transactional table: project_id is NULL until the sender's project is known.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10
"""
from alembic import op

from db.migrations.rls import run, system_log_rls

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES_DDL = [
    r"""
    CREATE TABLE public.whatsapp_webhook_events (
      message_id         VARCHAR(128) PRIMARY KEY,
      sender_phone_e164  VARCHAR(20) NOT NULL,
      sender_user_id     UUID NULL REFERENCES public.user_roles(user_id),
      project_id         VARCHAR(40) NULL REFERENCES public.projects(project_id),
      message_type       VARCHAR(20) NOT NULL,
      raw_message        JSONB NOT NULL,
      media_storage_path TEXT NULL,
      parsed_draft       JSONB NULL,
      processing_status  VARCHAR(16) NOT NULL DEFAULT 'PROCESSING'
                         CHECK (processing_status IN
                           ('PROCESSING', 'PROCESSED', 'IGNORED_SENDER', 'UNSUPPORTED', 'FAILED')),
      staging_table      VARCHAR(40) NULL,
      staging_id         UUID NULL,
      error_detail       TEXT NULL,
      claimed_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
      processed_at       TIMESTAMPTZ NULL,
      created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    r"CREATE INDEX ix_whatsapp_webhook_events_sender ON public.whatsapp_webhook_events (sender_user_id, created_at)",
]

# Security Lock #4: private bucket. No storage.objects policy is created for
# anon / authenticated, so only the backend (service_role) can read or write;
# images are served through short-lived signed URLs.
CREATE_BUCKET = r"""
INSERT INTO storage.buckets (id, name, public)
VALUES ('site-media', 'site-media', false)
ON CONFLICT (id) DO UPDATE SET public = false
"""

# Best effort: only an empty bucket is removed, and Supabase may forbid direct
# deletes from storage tables. A leftover private bucket is harmless.
DROP_BUCKET_IF_EMPTY = r"""
DO $do$
BEGIN
  DELETE FROM storage.buckets b
  WHERE b.id = 'site-media'
    AND NOT EXISTS (SELECT 1 FROM storage.objects o WHERE o.bucket_id = b.id);
EXCEPTION WHEN OTHERS THEN
  RAISE NOTICE 'site-media bucket left in place';
END
$do$
"""


def upgrade() -> None:
    run(op, TABLES_DDL)
    run(op, system_log_rls("whatsapp_webhook_events"))
    op.execute(CREATE_BUCKET)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.whatsapp_webhook_events")
    op.execute(DROP_BUCKET_IF_EMPTY)
