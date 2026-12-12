"""Streams #5 (Site Indents & Requisitions) and #6 (Hindrances & Scope Variations).

variation_orders is the VO register: rows are created unsigned by office roles;
only a DIRECTOR may record variation_order_signed_rate (RLS + CHECK).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-12
"""
from alembic import op

from db.migrations.rls import director_gated_ledger_rls, ledger_rls, run, staging_rls

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

GPS_CHECK = r"gps_coords ~ '^-?[0-9]{1,2}([.][0-9]+)?,[ ]?-?[0-9]{1,3}([.][0-9]+)?$'"
STATUS = r"""CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED'))"""
HINDRANCE_TYPES = "('rain', 'drawing_delay', 'client_extra', 'material_shortage')"
PARTIES = "('CLIENT', 'WEATHER', 'CONTRACTOR', 'VENDOR')"

TABLES_DDL = [
    # ---- Stream #5 -------------------------------------------------------
    rf"""
    CREATE TABLE public.site_indent_staging (
      staging_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      material_code             VARCHAR(40) NOT NULL,
      qty_needed                NUMERIC(15,3) NOT NULL CHECK (qty_needed > 0),
      unit                      VARCHAR(20) NOT NULL,
      required_by_date          DATE NOT NULL,
      section_name              VARCHAR(120) NOT NULL,
      section_id                VARCHAR(40) NULL,
      wbs_code                  VARCHAR(40) NULL,
      urgency_level             VARCHAR(8) NOT NULL DEFAULT 'NORMAL'
                                CHECK (urgency_level IN ('NORMAL', 'URGENT', 'CRITICAL')),
      "timestamp"               TIMESTAMPTZ NOT NULL,
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING' {STATUS},
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code)
    )
    """,
    r"CREATE INDEX ix_site_indent_staging_project ON public.site_indent_staging (project_id, entry_confirmation_status)",
    r"""
    CREATE TABLE public.site_indents (
      indent_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id             UUID NOT NULL UNIQUE,
      material_code          VARCHAR(40) NOT NULL,
      qty_needed             NUMERIC(15,3) NOT NULL CHECK (qty_needed > 0),
      unit                   VARCHAR(20) NOT NULL,
      unit_conversion_factor NUMERIC(18,6) NOT NULL CHECK (unit_conversion_factor > 0),
      qty_needed_base_unit   NUMERIC(15,3) NOT NULL CHECK (qty_needed_base_unit > 0),
      required_by_date       DATE NOT NULL,
      section_id             VARCHAR(40) NOT NULL,
      wbs_code               VARCHAR(40) NULL,
      urgency_level          VARCHAR(8) NOT NULL CHECK (urgency_level IN ('NORMAL', 'URGENT', 'CRITICAL')),
      draft_rfq_id           VARCHAR(40) NULL,
      draft_po_id            VARCHAR(40) NULL,
      "timestamp"            TIMESTAMPTZ NOT NULL,
      created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.site_indent_staging (project_id, staging_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code)
    )
    """,
    r"CREATE INDEX ix_site_indents_material ON public.site_indents (project_id, material_code)",
    # ---- Stream #6 -------------------------------------------------------
    rf"""
    CREATE TABLE public.hindrance_staging (
      staging_id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id        UUID NOT NULL REFERENCES public.user_roles(user_id),
      section_name                VARCHAR(120) NOT NULL,
      section_id                  VARCHAR(40) NULL,
      wbs_code                    VARCHAR(40) NULL,
      hindrance_or_variation_type VARCHAR(20) NOT NULL CHECK (hindrance_or_variation_type IN {HINDRANCE_TYPES}),
      responsibility_party        VARCHAR(10) NOT NULL CHECK (responsibility_party IN {PARTIES}),
      start_time                  TIMESTAMPTZ NOT NULL,
      end_time                    TIMESTAMPTZ NOT NULL,
      downtime_hours              NUMERIC(7,2) NOT NULL CHECK (downtime_hours >= 0),
      variation_executed_qty      NUMERIC(15,3) NULL CHECK (variation_executed_qty > 0),
      unit                        VARCHAR(20) NULL,
      supporting_instruction_ref  VARCHAR(120) NULL,
      description_text            TEXT NOT NULL,
      photo_proof                 TEXT NULL,
      gps_coords                  VARCHAR(40) NULL CHECK ({GPS_CHECK}),
      weather_log                 TEXT NULL,
      "timestamp"                 TIMESTAMPTZ NOT NULL,
      entry_confirmation_status   VARCHAR(10) NOT NULL DEFAULT 'PENDING' {STATUS},
      created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      CONSTRAINT hindrance_staging_time_order CHECK (end_time >= start_time),
      CONSTRAINT hindrance_staging_variation_only_for_extra CHECK (
        hindrance_or_variation_type = 'client_extra'
        OR (variation_executed_qty IS NULL AND unit IS NULL AND supporting_instruction_ref IS NULL)),
      CONSTRAINT hindrance_staging_variation_qty_has_unit CHECK (
        variation_executed_qty IS NULL OR unit IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_hindrance_staging_project ON public.hindrance_staging (project_id, entry_confirmation_status)",
    rf"""
    CREATE TABLE public.hindrance_log (
      hindrance_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id                  UUID NOT NULL UNIQUE,
      section_id                  VARCHAR(40) NOT NULL,
      wbs_code                    VARCHAR(40) NULL,
      hindrance_or_variation_type VARCHAR(20) NOT NULL CHECK (hindrance_or_variation_type IN {HINDRANCE_TYPES}),
      responsibility_party        VARCHAR(10) NOT NULL CHECK (responsibility_party IN {PARTIES}),
      start_time                  TIMESTAMPTZ NOT NULL,
      end_time                    TIMESTAMPTZ NOT NULL,
      downtime_hours              NUMERIC(7,2) NOT NULL CHECK (downtime_hours >= 0),
      variation_executed_qty      NUMERIC(15,3) NULL CHECK (variation_executed_qty > 0),
      unit                        VARCHAR(20) NULL,
      supporting_instruction_ref  VARCHAR(120) NULL,
      description_text            TEXT NOT NULL,
      photo_proof                 TEXT NULL,
      gps_coords                  VARCHAR(40) NULL CHECK ({GPS_CHECK}),
      weather_log                 TEXT NULL,
      "timestamp"                 TIMESTAMPTZ NOT NULL,
      created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, hindrance_id),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.hindrance_staging (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      CONSTRAINT hindrance_log_time_order CHECK (end_time >= start_time),
      CONSTRAINT hindrance_log_variation_only_for_extra CHECK (
        hindrance_or_variation_type = 'client_extra'
        OR (variation_executed_qty IS NULL AND unit IS NULL AND supporting_instruction_ref IS NULL)),
      CONSTRAINT hindrance_log_variation_qty_has_unit CHECK (
        variation_executed_qty IS NULL OR unit IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_hindrance_log_project ON public.hindrance_log (project_id, start_time)",
    # ---- VO register -------------------------------------------------------
    r"""
    CREATE TABLE public.variation_orders (
      variation_order_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                      VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      hindrance_id                    UUID NOT NULL,
      section_id                      VARCHAR(40) NOT NULL,
      unbilled_extra_item_description TEXT NOT NULL,
      executed_qty                    NUMERIC(15,3) NOT NULL CHECK (executed_qty > 0),
      unit                            VARCHAR(20) NOT NULL,
      supporting_instruction_ref      VARCHAR(120) NULL,
      variation_order_signed_rate     NUMERIC(15,2) NULL CHECK (variation_order_signed_rate >= 0),
      signed_by_user_id               UUID NULL REFERENCES public.user_roles(user_id),
      signed_at                       TIMESTAMPTZ NULL,
      created_at                      TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, hindrance_id),
      FOREIGN KEY (project_id, hindrance_id) REFERENCES public.hindrance_log (project_id, hindrance_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      CONSTRAINT variation_orders_signed_complete CHECK (
        variation_order_signed_rate IS NULL
        OR (signed_by_user_id IS NOT NULL AND signed_at IS NOT NULL))
    )
    """,
]

TABLES = ("site_indent_staging", "site_indents", "hindrance_staging", "hindrance_log", "variation_orders")


def upgrade() -> None:
    run(op, TABLES_DDL)
    run(op, staging_rls("site_indent_staging"))
    run(op, ledger_rls("site_indents"))
    run(op, staging_rls("hindrance_staging"))
    run(op, ledger_rls("hindrance_log"))
    run(op, director_gated_ledger_rls(
        "variation_orders", "variation_order_signed_rate IS NULL AND signed_by_user_id IS NULL"))


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
