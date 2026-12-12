"""Slice 4B: approval gates, PO approval, VO signature trigger, LangGraph checkpoint schema.

* purchase_orders gains po_approval_status / approved_by_user_id / approved_at / created_by_user_id /
  source_indent_id. Existing rows are backfilled to APPROVED. A trigger enforces the approver's role and
  approval_limit_inr on the PENDING_APPROVAL -> APPROVED transition, and (for authenticated sessions) forbids
  creating a PO as already approved or editing the lines of an approved PO.
* variation_orders gains the Director-only signature trigger the NCR and RA-bill tables already have.
* approval_requests / approval_decisions: the queryable approval inbox and the idempotent decision log.
  Read-only for authenticated office members; only the backend service connection writes.
* langgraph schema: the PostgresSaver checkpoint tables (DDL frozen from langgraph-checkpoint-postgres 3.2.1,
  checkpoint_migrations v0-v9 pre-recorded so the library's own setup() would be a no-op). RLS is enabled and
  every client role is revoked; the backend's service connection owns them. The app never calls setup().
  NOTE: upgrading langgraph-checkpoint-postgres to a version that adds checkpoint migrations needs a NEW
  Alembic revision carrying that DDL.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-13
"""
from alembic import op

from db.migrations.rls import approval_queue_rls, run

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

PO_COLUMNS = [
    r"""
    ALTER TABLE public.purchase_orders
      ADD COLUMN po_approval_status VARCHAR(20) NOT NULL DEFAULT 'PENDING_APPROVAL'
        CONSTRAINT purchase_orders_approval_status_check
        CHECK (po_approval_status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED')),
      ADD COLUMN approved_by_user_id UUID NULL REFERENCES public.user_roles(user_id),
      ADD COLUMN approved_at TIMESTAMPTZ NULL,
      ADD COLUMN created_by_user_id UUID NULL REFERENCES public.user_roles(user_id),
      ADD COLUMN source_indent_id UUID NULL REFERENCES public.site_indents(indent_id)
    """,
    # Legacy rows pre-date the gate: they are treated as already approved (approver unknown).
    "UPDATE public.purchase_orders SET po_approval_status = 'APPROVED', approved_at = created_at",
    # NOT VALID: enforced for every new / updated row, not re-checked against the legacy backfill.
    r"""
    ALTER TABLE public.purchase_orders ADD CONSTRAINT po_approved_complete CHECK (
      po_approval_status <> 'APPROVED' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)
    ) NOT VALID
    """,
    "CREATE INDEX ix_purchase_orders_status ON public.purchase_orders (project_id, po_approval_status)",
]

PO_AUTHORITY_FN = r"""
CREATE OR REPLACE FUNCTION private.require_po_approval_authority()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
DECLARE
  v_uid   uuid := (SELECT auth.uid());
  v_role  text;
  v_limit numeric;
  v_total numeric;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.po_approval_status <> 'PENDING_APPROVAL' AND v_uid IS NOT NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'a purchase order is created as PENDING_APPROVAL; it is approved through the approval gate';
    END IF;
    RETURN NEW;
  END IF;

  IF OLD.po_approval_status <> 'PENDING_APPROVAL' AND NEW.po_approval_status <> OLD.po_approval_status THEN
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
      MESSAGE = 'a decided purchase order cannot change its approval status';
  END IF;

  IF OLD.po_approval_status = 'PENDING_APPROVAL' AND NEW.po_approval_status = 'APPROVED' THEN
    SELECT u.role, u.approval_limit_inr INTO v_role, v_limit
      FROM public.user_roles u WHERE u.user_id = NEW.approved_by_user_id AND u.is_active;
    IF v_role IS NULL OR v_role NOT IN ('BILLING_ENGINEER', 'ADMIN', 'DIRECTOR') THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'a purchase order is approved only by an active Billing Engineer, Admin or Director';
    END IF;
    IF v_uid IS NOT NULL AND NEW.approved_by_user_id <> v_uid THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'approved_by_user_id must be the approving user';
    END IF;
    SELECT COALESCE(SUM(round(l.po_qty * l.po_unit_rate, 2)), 0) INTO v_total
      FROM public.purchase_order_lines l WHERE l.project_id = NEW.project_id AND l.po_number = NEW.po_number;
    IF v_total <= 0 THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'a purchase order without lines cannot be approved';
    END IF;
    IF v_total > v_limit THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'purchase order total exceeds the approver approval_limit_inr: Director approval needed';
    END IF;
  END IF;
  RETURN NEW;
END
$fn$
"""

PO_LINES_FN = r"""
CREATE OR REPLACE FUNCTION private.lock_approved_po_lines()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  IF (SELECT auth.uid()) IS NOT NULL AND EXISTS (
       SELECT 1 FROM public.purchase_orders p
       WHERE p.project_id = NEW.project_id AND p.po_number = NEW.po_number
         AND p.po_approval_status <> 'PENDING_APPROVAL') THEN
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
      MESSAGE = 'the lines of a decided purchase order cannot be changed';
  END IF;
  RETURN NEW;
END
$fn$
"""

VO_SIGNATURE_FN = r"""
CREATE OR REPLACE FUNCTION private.require_director_vo_signature()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.variation_order_signed_rate IS NOT NULL AND NEW.variation_order_signed_rate IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
      MESSAGE = 'a signed variation order rate cannot be removed';
  END IF;
  IF NEW.variation_order_signed_rate IS NOT NULL
     AND (TG_OP = 'INSERT' OR OLD.variation_order_signed_rate IS DISTINCT FROM NEW.variation_order_signed_rate) THEN
    IF NOT EXISTS (
      SELECT 1 FROM public.user_roles u
      WHERE u.user_id = NEW.signed_by_user_id AND u.role = 'DIRECTOR' AND u.is_active
    ) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'a variation order rate is signed only by an active DIRECTOR';
    END IF;
    IF (SELECT auth.uid()) IS NOT NULL AND NEW.signed_by_user_id <> (SELECT auth.uid()) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'signed_by_user_id must be the signing user';
    END IF;
  END IF;
  RETURN NEW;
END
$fn$
"""

APPROVAL_TABLES = [
    r"""
    CREATE TABLE public.approval_requests (
      approval_request_id  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      gate_type            VARCHAR(20) NOT NULL CHECK (gate_type IN (
                             'EMB_BATCH', 'PURCHASE_ORDER', 'VENDOR_INVOICE', 'VARIATION_ORDER',
                             'NCR_CLOSURE', 'RA_BILL')),
      subject_ref          VARCHAR(120) NOT NULL,
      subject_amount_inr   NUMERIC(15,2) NULL CHECK (subject_amount_inr >= 0),
      director_only        BOOLEAN NOT NULL DEFAULT false,
      escalated_to_director BOOLEAN NOT NULL DEFAULT false,
      thread_id            VARCHAR(80) NOT NULL UNIQUE,
      status               VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                           CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')),
      payload              JSONB NOT NULL DEFAULT '{}'::jsonb,
      requested_by_user_id UUID NOT NULL REFERENCES public.user_roles(user_id),
      decided_by_user_id   UUID NULL REFERENCES public.user_roles(user_id),
      decided_at           TIMESTAMPTZ NULL,
      decision_note        TEXT NULL,
      last_error           TEXT NULL,
      notified_at          TIMESTAMPTZ NULL,
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT approval_requests_decided_complete CHECK (
        status IN ('PENDING', 'CANCELLED') OR (decided_by_user_id IS NOT NULL AND decided_at IS NOT NULL))
    )
    """,
    # One live request per subject: starting the same gate twice returns the existing PENDING row.
    r"""CREATE UNIQUE INDEX uq_approval_requests_live_subject
        ON public.approval_requests (gate_type, project_id, subject_ref) WHERE status = 'PENDING'""",
    "CREATE INDEX ix_approval_requests_inbox ON public.approval_requests (project_id, status, created_at)",
    r"""
    CREATE TABLE public.approval_decisions (
      decision_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      approval_request_id  UUID NOT NULL REFERENCES public.approval_requests(approval_request_id),
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      idempotency_key      VARCHAR(128) NOT NULL UNIQUE,
      decided_by_user_id   UUID NOT NULL REFERENCES public.user_roles(user_id),
      decision             VARCHAR(10) NOT NULL CHECK (decision IN ('APPROVE', 'REJECT')),
      note                 TEXT NULL,
      request_hash         CHAR(64) NOT NULL,
      result_status        VARCHAR(10) NOT NULL DEFAULT 'PROCESSING'
                           CHECK (result_status IN ('PROCESSING', 'APPLIED', 'FAILED')),
      result_body          JSONB NULL,
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_approval_decisions_request ON public.approval_decisions (approval_request_id)",
]

# --- LangGraph PostgresSaver DDL (langgraph-checkpoint-postgres 3.2.1, MIGRATIONS[0..9]) ---------------
LANGGRAPH_TABLES = ("checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes")
LANGGRAPH_DDL = [
    "CREATE SCHEMA langgraph",
    "REVOKE ALL ON SCHEMA langgraph FROM PUBLIC, anon, authenticated",
    "CREATE TABLE langgraph.checkpoint_migrations (v INTEGER PRIMARY KEY)",
    r"""
    CREATE TABLE langgraph.checkpoints (
      thread_id TEXT NOT NULL,
      checkpoint_ns TEXT NOT NULL DEFAULT '',
      checkpoint_id TEXT NOT NULL,
      parent_checkpoint_id TEXT,
      type TEXT,
      checkpoint JSONB NOT NULL,
      metadata JSONB NOT NULL DEFAULT '{}',
      PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
    )""",
    r"""
    CREATE TABLE langgraph.checkpoint_blobs (
      thread_id TEXT NOT NULL,
      checkpoint_ns TEXT NOT NULL DEFAULT '',
      channel TEXT NOT NULL,
      version TEXT NOT NULL,
      type TEXT NOT NULL,
      blob BYTEA,
      PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
    )""",
    r"""
    CREATE TABLE langgraph.checkpoint_writes (
      thread_id TEXT NOT NULL,
      checkpoint_ns TEXT NOT NULL DEFAULT '',
      checkpoint_id TEXT NOT NULL,
      task_id TEXT NOT NULL,
      idx INTEGER NOT NULL,
      channel TEXT NOT NULL,
      type TEXT,
      blob BYTEA NOT NULL,
      task_path TEXT NOT NULL DEFAULT '',
      PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
    )""",
    "CREATE INDEX checkpoints_thread_id_idx ON langgraph.checkpoints (thread_id)",
    "CREATE INDEX checkpoint_blobs_thread_id_idx ON langgraph.checkpoint_blobs (thread_id)",
    "CREATE INDEX checkpoint_writes_thread_id_idx ON langgraph.checkpoint_writes (thread_id)",
    "INSERT INTO langgraph.checkpoint_migrations (v) SELECT g FROM generate_series(0, 9) AS g",
]


def _lock_langgraph(table: str):
    return [
        f"ALTER TABLE langgraph.{table} ENABLE ROW LEVEL SECURITY",
        f"REVOKE ALL ON langgraph.{table} FROM PUBLIC, anon, authenticated",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON langgraph.{table} TO service_role",
    ]


def upgrade() -> None:
    run(op, PO_COLUMNS)
    op.execute(PO_AUTHORITY_FN)
    op.execute(PO_LINES_FN)
    op.execute(VO_SIGNATURE_FN)
    for fn in ("require_po_approval_authority()", "lock_approved_po_lines()", "require_director_vo_signature()"):
        op.execute(f"REVOKE ALL ON FUNCTION private.{fn} FROM PUBLIC")
    op.execute("CREATE TRIGGER trg_purchase_orders_approval BEFORE INSERT OR UPDATE ON public.purchase_orders "
               "FOR EACH ROW EXECUTE FUNCTION private.require_po_approval_authority()")
    op.execute("CREATE TRIGGER trg_po_lines_lock BEFORE INSERT OR UPDATE ON public.purchase_order_lines "
               "FOR EACH ROW EXECUTE FUNCTION private.lock_approved_po_lines()")
    op.execute("CREATE TRIGGER trg_variation_orders_director_signature BEFORE INSERT OR UPDATE "
               "ON public.variation_orders FOR EACH ROW EXECUTE FUNCTION private.require_director_vo_signature()")

    run(op, APPROVAL_TABLES)
    run(op, approval_queue_rls("approval_requests"))
    run(op, approval_queue_rls("approval_decisions"))

    run(op, LANGGRAPH_DDL)
    for t in LANGGRAPH_TABLES:
        run(op, _lock_langgraph(t))


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS langgraph CASCADE")
    for t in ("approval_decisions", "approval_requests"):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
    op.execute("DROP TRIGGER IF EXISTS trg_variation_orders_director_signature ON public.variation_orders")
    op.execute("DROP TRIGGER IF EXISTS trg_po_lines_lock ON public.purchase_order_lines")
    op.execute("DROP TRIGGER IF EXISTS trg_purchase_orders_approval ON public.purchase_orders")
    for fn in ("require_director_vo_signature()", "lock_approved_po_lines()", "require_po_approval_authority()"):
        op.execute(f"DROP FUNCTION IF EXISTS private.{fn}")
    op.execute("DROP INDEX IF EXISTS public.ix_purchase_orders_status")
    op.execute("ALTER TABLE public.purchase_orders DROP CONSTRAINT IF EXISTS po_approved_complete")
    op.execute("""ALTER TABLE public.purchase_orders
                  DROP COLUMN IF EXISTS source_indent_id, DROP COLUMN IF EXISTS created_by_user_id,
                  DROP COLUMN IF EXISTS approved_at, DROP COLUMN IF EXISTS approved_by_user_id,
                  DROP COLUMN IF EXISTS po_approval_status""")
