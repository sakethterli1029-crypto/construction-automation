"""Ongoing-site cutover baselines, split into 4 sub-tables by natural granularity.

CLAUDE.md translation rule #2 + workflow rule #2 (immutable Day-0 anchors).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-10
"""
from alembic import op

from db.migrations.rls import cutover_rls, run

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

CUTOVER_TABLES = ("cutover_project_baseline", "cutover_section_boq_baseline",
                  "cutover_material_baseline", "cutover_subcontractor_baseline")

TABLES_DDL = [
    # Project level (project_id)
    r"""
    CREATE TABLE public.cutover_project_baseline (
      project_id                     VARCHAR(40) PRIMARY KEY REFERENCES public.projects(project_id),
      cutover_date                   DATE NOT NULL,
      opening_billed_amount          NUMERIC(15,2) NOT NULL CHECK (opening_billed_amount >= 0),
      opening_actual_cost_spent      NUMERIC(15,2) NOT NULL CHECK (opening_actual_cost_spent >= 0),
      opening_locked_retention       NUMERIC(15,2) NOT NULL CHECK (opening_locked_retention >= 0),
      opening_client_advance_balance NUMERIC(15,2) NOT NULL CHECK (opening_client_advance_balance >= 0),
      created_at                     TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT cutover_retention_within_billed CHECK (opening_locked_retention <= opening_billed_amount)
    )
    """,
    # Section + BOQ level (project_id, section_id, boq_item_code)
    r"""
    CREATE TABLE public.cutover_section_boq_baseline (
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      section_id           VARCHAR(40) NOT NULL,
      boq_item_code        VARCHAR(40) NOT NULL,
      opening_executed_qty NUMERIC(15,3) NOT NULL CHECK (opening_executed_qty >= 0),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, section_id, boq_item_code),
      FOREIGN KEY (project_id) REFERENCES public.cutover_project_baseline (project_id),
      FOREIGN KEY (project_id, section_id, boq_item_code)
        REFERENCES public.section_boq_allocations (project_id, section_id, boq_item_code)
    )
    """,
    # Material level (project_id, material_code)
    r"""
    CREATE TABLE public.cutover_material_baseline (
      project_id        VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      material_code     VARCHAR(40) NOT NULL,
      opening_stock_qty NUMERIC(15,3) NOT NULL CHECK (opening_stock_qty >= 0),  -- base_material_unit
      created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, material_code),
      FOREIGN KEY (project_id) REFERENCES public.cutover_project_baseline (project_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code)
    )
    """,
    # Subcontractor level (project_id, subcontractor_id)
    r"""
    CREATE TABLE public.cutover_subcontractor_baseline (
      project_id                    VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id              VARCHAR(40) NOT NULL,
      opening_subcontractor_advance NUMERIC(15,2) NOT NULL CHECK (opening_subcontractor_advance >= 0),
      created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, subcontractor_id),
      FOREIGN KEY (project_id) REFERENCES public.cutover_project_baseline (project_id),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id)
    )
    """,
]


def _immutability_triggers(table: str):
    return [
        f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE OR DELETE ON public.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION private.block_mutation()",
        f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON public.{table} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION private.block_mutation()",
    ]


def upgrade() -> None:
    run(op, TABLES_DDL)
    for t in CUTOVER_TABLES:
        run(op, _immutability_triggers(t))
        run(op, cutover_rls(t))


def downgrade() -> None:
    for t in reversed(CUTOVER_TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
