"""Stream #1 Work Done & Measurements: PENDING staging -> locked eMB ledger.

Includes the Phase 1 QA/QC deferral hooks (pour_batch_id, billing_hold_status).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10
"""
from alembic import op

from db.migrations.rls import ledger_rls, run, staging_rls

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

GPS_CHECK = r"gps_coords ~ '^-?[0-9]{1,2}([.][0-9]+)?,[ ]?-?[0-9]{1,3}([.][0-9]+)?$'"

TABLES_DDL = [
    rf"""
    CREATE TABLE public.work_done_staging (
      staging_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      section_name              VARCHAR(120) NOT NULL,   -- raw text as typed on WhatsApp
      section_id                VARCHAR(40) NULL,        -- resolved by the fuzzy matcher / list pick
      wbs_code                  VARCHAR(40) NULL,
      boq_item_code             VARCHAR(40) NULL,
      entry_type                VARCHAR(6) NOT NULL DEFAULT 'ADD' CHECK (entry_type IN ('ADD', 'DEDUCT')),
      subcontractor_id          VARCHAR(40) NULL,
      pour_batch_id             UUID NULL,
      length_m                  NUMERIC(12,3) NULL CHECK (length_m >= 0),
      breadth_m                 NUMERIC(12,3) NULL CHECK (breadth_m >= 0),
      depth_or_height_m         NUMERIC(12,3) NULL CHECK (depth_or_height_m >= 0),
      count_or_raw_qty          NUMERIC(15,3) NULL CHECK (count_or_raw_qty >= 0),
      unit                      VARCHAR(20) NULL,
      live_photo_proof          TEXT NULL,               -- private Storage object path
      gps_coords                VARCHAR(40) NULL CHECK ({GPS_CHECK}),
      "timestamp"               TIMESTAMPTZ NOT NULL,
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                                CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT work_done_staging_has_measurement CHECK (
        count_or_raw_qty IS NOT NULL OR length_m IS NOT NULL
        OR breadth_m IS NOT NULL OR depth_or_height_m IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_work_done_staging_project ON public.work_done_staging (project_id, entry_confirmation_status)",
    rf"""
    CREATE TABLE public.emb_entries (
      emb_entry_id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                    VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id                    UUID NOT NULL UNIQUE,
      section_id                    VARCHAR(40) NOT NULL,
      wbs_code                      VARCHAR(40) NULL,
      boq_item_code                 VARCHAR(40) NOT NULL,
      entry_type                    VARCHAR(6) NOT NULL CHECK (entry_type IN ('ADD', 'DEDUCT')),
      subcontractor_id              VARCHAR(40) NULL,
      pour_batch_id                 UUID NULL,                                   -- Phase 2 QA/QC hook
      length_m                      NUMERIC(12,3) NULL CHECK (length_m >= 0),
      breadth_m                     NUMERIC(12,3) NULL CHECK (breadth_m >= 0),
      depth_or_height_m             NUMERIC(12,3) NULL CHECK (depth_or_height_m >= 0),
      count_or_raw_qty              NUMERIC(15,3) NULL CHECK (count_or_raw_qty >= 0),
      unit                          VARCHAR(20) NOT NULL,
      computed_qty                  NUMERIC(15,3) NOT NULL CHECK (computed_qty >= 0),
      cumulative_qty                NUMERIC(15,3) NOT NULL CHECK (cumulative_qty >= 0),
      photo_and_gps_audit_link      TEXT NULL,
      "timestamp"                   TIMESTAMPTZ NOT NULL,
      billing_hold_status           VARCHAR(12) NOT NULL DEFAULT 'READY',        -- Phase 2 QA/QC hook
      billing_engineer_emb_approval VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                                    CHECK (billing_engineer_emb_approval IN ('PENDING', 'APPROVED', 'REJECTED')),
      approved_by_user_id           UUID NULL REFERENCES public.user_roles(user_id),
      approved_at                   TIMESTAMPTZ NULL,
      created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT emb_entries_billing_hold_status_check
        CHECK (billing_hold_status IN ('READY', 'HOLD_BILLING')),
      CONSTRAINT emb_entries_approval_complete CHECK (
        billing_engineer_emb_approval <> 'APPROVED'
        OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.work_done_staging (project_id, staging_id),
      -- an item may only be measured in a section it is allocated to
      FOREIGN KEY (project_id, section_id, boq_item_code)
        REFERENCES public.section_boq_allocations (project_id, section_id, boq_item_code),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT emb_entries_has_measurement CHECK (
        count_or_raw_qty IS NOT NULL OR length_m IS NOT NULL
        OR breadth_m IS NOT NULL OR depth_or_height_m IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_emb_entries_section_item ON public.emb_entries (project_id, section_id, boq_item_code)",
]


def upgrade() -> None:
    run(op, TABLES_DDL)
    run(op, staging_rls("work_done_staging"))
    run(op, ledger_rls("emb_entries"))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.emb_entries")
    op.execute("DROP TABLE IF EXISTS public.work_done_staging")
