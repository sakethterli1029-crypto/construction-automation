"""Stream #7 + ITP Quality Baselines: Phase 2 pour & cube-test lock.

pour_batches / cube_test_reminders anchor the auto-generated pour_batch_id and
the Day 7 / Day 28 reminder schedule. emb_entries.pour_batch_id (a Phase 1 hook
column) becomes a real FK. NCR closure is Director-only, enforced by RLS (the
UPDATE policy), by a CHECK, and by a SECURITY DEFINER trigger.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-12
"""
from alembic import op

from db.migrations.rls import director_gated_ledger_rls, ledger_rls, project_master_rls, run, staging_rls

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

STATUS = r"""CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED'))"""

TABLES_DDL = [
    r"""
    CREATE TABLE public.itp_quality_baselines (
      project_id                         VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      boq_item_code                      VARCHAR(40) NOT NULL,
      mandatory_checklist_id             VARCHAR(40) NOT NULL,
      cube_test_required_flag            BOOLEAN NOT NULL DEFAULT false,
      test_intervals_days                INTEGER[] NOT NULL DEFAULT ARRAY[7, 28],
      target_characteristic_strength_mpa NUMERIC(6,2) NULL CHECK (target_characteristic_strength_mpa > 0),
      created_at                         TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, boq_item_code),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      CONSTRAINT itp_cube_needs_target_and_intervals CHECK (
        NOT cube_test_required_flag
        OR (target_characteristic_strength_mpa IS NOT NULL AND cardinality(test_intervals_days) >= 1))
    )
    """,
    r"""
    CREATE TABLE public.pour_batches (
      pour_batch_id        UUID PRIMARY KEY,
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id           UUID NOT NULL UNIQUE,
      section_id           VARCHAR(40) NOT NULL,
      boq_item_code        VARCHAR(40) NOT NULL,
      pour_date            DATE NOT NULL,
      submitted_by_user_id UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, pour_batch_id),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.work_done_staging (project_id, staging_id),
      FOREIGN KEY (project_id, section_id, boq_item_code)
        REFERENCES public.section_boq_allocations (project_id, section_id, boq_item_code)
    )
    """,
    r"""
    CREATE TABLE public.cube_test_reminders (
      reminder_id     UUID PRIMARY KEY,
      project_id      VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      pour_batch_id   UUID NOT NULL,
      test_age_days   INTEGER NOT NULL CHECK (test_age_days > 0),
      due_date        DATE NOT NULL,
      reminder_status VARCHAR(16) NOT NULL DEFAULT 'SCHEDULED'
                      CHECK (reminder_status IN ('SCHEDULED', 'SENT', 'RESULT_RECORDED')),
      sent_at         TIMESTAMPTZ NULL,
      created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (pour_batch_id, test_age_days),
      FOREIGN KEY (project_id, pour_batch_id) REFERENCES public.pour_batches (project_id, pour_batch_id),
      CONSTRAINT cube_reminders_sent_has_time CHECK (reminder_status = 'SCHEDULED' OR sent_at IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_cube_test_reminders_due ON public.cube_test_reminders (reminder_status, due_date)",
    # Backfill: any eMB row already carrying a Phase 1 pour_batch_id gets its pour_batches
    # anchor, so the FK below never fails on existing data. (No reminders: historic pours.)
    r"""
    INSERT INTO public.pour_batches
      (pour_batch_id, project_id, staging_id, section_id, boq_item_code, pour_date, submitted_by_user_id)
    SELECT DISTINCT ON (e.pour_batch_id)
           e.pour_batch_id, e.project_id, e.staging_id, e.section_id, e.boq_item_code,
           (e."timestamp" AT TIME ZONE 'Asia/Kolkata')::date, s.submitted_by_user_id
    FROM public.emb_entries e
    JOIN public.work_done_staging s ON s.project_id = e.project_id AND s.staging_id = e.staging_id
    WHERE e.pour_batch_id IS NOT NULL
    ORDER BY e.pour_batch_id, e."timestamp"
    ON CONFLICT DO NOTHING
    """,
    # the Phase 1 hook column becomes a real FK
    r"""
    ALTER TABLE public.emb_entries
      ADD CONSTRAINT fk_emb_entries_pour_batch
      FOREIGN KEY (project_id, pour_batch_id) REFERENCES public.pour_batches (project_id, pour_batch_id)
    """,
    rf"""
    CREATE TABLE public.qa_qc_staging (
      staging_id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id        UUID NOT NULL REFERENCES public.user_roles(user_id),
      section_name                VARCHAR(120) NOT NULL,
      section_id                  VARCHAR(40) NULL,
      boq_item_code               VARCHAR(40) NULL,
      pour_batch_id               UUID NULL,
      itp_checklist_responses     JSONB NULL,
      slump_mm                    NUMERIC(7,1) NULL CHECK (slump_mm >= 0),
      cube_test_age_days          INTEGER NULL CHECK (cube_test_age_days > 0),
      compressive_strength_mpa    NUMERIC(6,2) NULL CHECK (compressive_strength_mpa > 0),
      lab_slip_photo              TEXT NULL,
      "timestamp"                 TIMESTAMPTZ NOT NULL,
      entry_confirmation_status   VARCHAR(10) NOT NULL DEFAULT 'PENDING' {STATUS},
      created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      FOREIGN KEY (project_id, pour_batch_id) REFERENCES public.pour_batches (project_id, pour_batch_id),
      CONSTRAINT qa_qc_staging_strength_has_age CHECK (
        compressive_strength_mpa IS NULL OR cube_test_age_days IS NOT NULL),
      CONSTRAINT qa_qc_staging_has_content CHECK (
        slump_mm IS NOT NULL OR compressive_strength_mpa IS NOT NULL OR itp_checklist_responses IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_qa_qc_staging_project ON public.qa_qc_staging (project_id, entry_confirmation_status)",
    r"""
    CREATE TABLE public.qa_qc_checks (
      qa_qc_check_id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                         VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id                         UUID NOT NULL UNIQUE,
      section_id                         VARCHAR(40) NOT NULL,
      boq_item_code                      VARCHAR(40) NOT NULL,
      pour_batch_id                      UUID NULL,
      itp_checklist_responses            JSONB NULL,
      slump_mm                           NUMERIC(7,1) NULL CHECK (slump_mm >= 0),
      cube_test_age_days                 INTEGER NULL CHECK (cube_test_age_days > 0),
      compressive_strength_mpa           NUMERIC(6,2) NULL CHECK (compressive_strength_mpa > 0),
      target_characteristic_strength_mpa NUMERIC(6,2) NULL CHECK (target_characteristic_strength_mpa > 0),
      lab_slip_photo                     TEXT NULL,
      early_age_low_flag                 BOOLEAN NOT NULL DEFAULT false,
      pass_fail_status                   VARCHAR(4) NOT NULL CHECK (pass_fail_status IN ('PASS', 'FAIL')),
      ncr_id                             VARCHAR(40) NULL,
      ncr_closure_signoff                BOOLEAN NOT NULL DEFAULT false,
      ncr_closed_by_user_id              UUID NULL REFERENCES public.user_roles(user_id),
      ncr_closed_at                      TIMESTAMPTZ NULL,
      "timestamp"                        TIMESTAMPTZ NOT NULL,
      created_at                         TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.qa_qc_staging (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      FOREIGN KEY (project_id, pour_batch_id) REFERENCES public.pour_batches (project_id, pour_batch_id),
      CONSTRAINT qa_qc_checks_fail_has_ncr CHECK ((pass_fail_status = 'FAIL') = (ncr_id IS NOT NULL)),
      CONSTRAINT qa_qc_checks_closure_complete CHECK (
        NOT ncr_closure_signoff
        OR (ncr_id IS NOT NULL AND ncr_closed_by_user_id IS NOT NULL AND ncr_closed_at IS NOT NULL)),
      CONSTRAINT qa_qc_checks_fail_has_pour CHECK (pass_fail_status = 'PASS' OR pour_batch_id IS NOT NULL)
    )
    """,
    r"CREATE UNIQUE INDEX uq_qa_qc_checks_ncr ON public.qa_qc_checks (project_id, ncr_id) WHERE ncr_id IS NOT NULL",
    r"CREATE INDEX ix_qa_qc_checks_pour ON public.qa_qc_checks (project_id, pour_batch_id)",
]

NCR_TRIGGER_FN = r"""
CREATE OR REPLACE FUNCTION private.require_director_ncr_closure()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.ncr_closure_signoff AND NOT NEW.ncr_closure_signoff THEN
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
      MESSAGE = 'an NCR closure sign-off cannot be reopened';
  END IF;
  IF NEW.ncr_closure_signoff AND (TG_OP = 'INSERT' OR NOT OLD.ncr_closure_signoff) THEN
    IF NOT EXISTS (
      SELECT 1 FROM public.user_roles u
      WHERE u.user_id = NEW.ncr_closed_by_user_id AND u.role = 'DIRECTOR' AND u.is_active
    ) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'ncr_closure_signoff requires an active DIRECTOR as ncr_closed_by_user_id';
    END IF;
    IF (SELECT auth.uid()) IS NOT NULL AND NEW.ncr_closed_by_user_id <> (SELECT auth.uid()) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'ncr_closed_by_user_id must be the signing user';
    END IF;
  END IF;
  RETURN NEW;
END
$fn$
"""

TABLES = ("itp_quality_baselines", "pour_batches", "cube_test_reminders", "qa_qc_staging", "qa_qc_checks")


def upgrade() -> None:
    run(op, TABLES_DDL)
    op.execute(NCR_TRIGGER_FN)
    op.execute("REVOKE ALL ON FUNCTION private.require_director_ncr_closure() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_qa_qc_checks_ncr_director BEFORE INSERT OR UPDATE ON public.qa_qc_checks "
        "FOR EACH ROW EXECUTE FUNCTION private.require_director_ncr_closure()")
    run(op, project_master_rls("itp_quality_baselines"))
    run(op, ledger_rls("pour_batches"))
    run(op, ledger_rls("cube_test_reminders"))
    run(op, staging_rls("qa_qc_staging"))
    run(op, director_gated_ledger_rls(
        "qa_qc_checks", "ncr_closure_signoff = false AND ncr_closed_by_user_id IS NULL"))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.qa_qc_checks")
    op.execute("DROP FUNCTION IF EXISTS private.require_director_ncr_closure()")
    op.execute("DROP TABLE IF EXISTS public.qa_qc_staging")
    op.execute("ALTER TABLE public.emb_entries DROP CONSTRAINT IF EXISTS fk_emb_entries_pour_batch")
    op.execute("DROP TABLE IF EXISTS public.cube_test_reminders")
    op.execute("DROP TABLE IF EXISTS public.pour_batches")
    op.execute("DROP TABLE IF EXISTS public.itp_quality_baselines")
