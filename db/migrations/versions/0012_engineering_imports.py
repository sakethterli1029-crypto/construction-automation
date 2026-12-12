"""Direct engineering imports: Bar Bending Schedule and Survey / Earthwork cross-sections.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-12
"""
from alembic import op

from db.migrations.rls import project_master_rls, run

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

TABLES_DDL = [
    r"""
    CREATE TABLE public.bar_bending_schedules (
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      bbs_id                    VARCHAR(40) NOT NULL,
      section_id                VARCHAR(40) NOT NULL,
      boq_item_code             VARCHAR(40) NOT NULL,
      bar_diameter_mm           NUMERIC(6,2) NOT NULL CHECK (bar_diameter_mm > 0),
      cutting_length_m          NUMERIC(12,3) NOT NULL CHECK (cutting_length_m > 0),
      bar_count                 INTEGER NOT NULL CHECK (bar_count > 0),
      theoretical_steel_weight_kg NUMERIC(15,3) NOT NULL CHECK (theoretical_steel_weight_kg > 0),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, bbs_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code)
    )
    """,
    r"""
    CREATE TABLE public.survey_cross_sections (
      project_id          VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      chainage_or_section VARCHAR(60) NOT NULL,
      initial_ground_level NUMERIC(10,3) NOT NULL,
      design_level        NUMERIC(10,3) NOT NULL,
      cut_volume_cum      NUMERIC(15,3) NOT NULL CHECK (cut_volume_cum >= 0),
      fill_volume_cum     NUMERIC(15,3) NOT NULL CHECK (fill_volume_cum >= 0),
      created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, chainage_or_section)
    )
    """,
]

TABLES = ("bar_bending_schedules", "survey_cross_sections")


def upgrade() -> None:
    run(op, TABLES_DDL)
    for t in TABLES:
        run(op, project_master_rls(t))


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
