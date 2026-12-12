"""Streams #3 (Labour & Subcontractor Attendance) and #4 (Plant & Machinery).

Trade wage rate card, machinery/assets master, and PENDING staging -> locked
ledger pairs. The meter rollback rule (end >= start) is also a DB CHECK.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-12
"""
from alembic import op

from db.migrations.rls import entity_rls, ledger_rls, project_master_rls, run, staging_rls

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

STATUS = r"""CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED'))"""

TABLES_DDL = [
    r"""
    CREATE TABLE public.trade_wage_rates (
      project_id               VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      trade                    VARCHAR(40) NOT NULL,
      standard_daily_wage_rate NUMERIC(15,2) NOT NULL CHECK (standard_daily_wage_rate > 0),
      created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, trade)
    )
    """,
    r"""
    CREATE TABLE public.machinery_assets (
      asset_id                      VARCHAR(40) PRIMARY KEY,
      entity_or_division_id         VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      asset_name                    VARCHAR(120) NOT NULL,
      asset_type                    VARCHAR(60) NOT NULL,
      ownership_type                VARCHAR(6) NOT NULL CHECK (ownership_type IN ('owned', 'rented')),
      rental_billing_basis          VARCHAR(8) NULL CHECK (rental_billing_basis IN ('HOURLY', 'DAILY', 'MONTHLY')),
      rental_rate                   NUMERIC(15,2) NULL CHECK (rental_rate >= 0),
      owned_asset_daily_cost        NUMERIC(15,2) NULL CHECK (owned_asset_daily_cost >= 0),
      meter_unit                    VARCHAR(5) NOT NULL CHECK (meter_unit IN ('HOURS', 'KM')),
      standard_fuel_liters_per_hour NUMERIC(15,3) NULL CHECK (standard_fuel_liters_per_hour >= 0),
      standard_km_per_liter         NUMERIC(15,3) NULL CHECK (standard_km_per_liter >= 0),
      vendor_id                     VARCHAR(40) NULL REFERENCES public.vendors(vendor_id),
      created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT machinery_assets_rented_terms CHECK (
        ownership_type <> 'rented' OR (rental_billing_basis IS NOT NULL AND rental_rate IS NOT NULL)),
      CONSTRAINT machinery_assets_owned_cost CHECK (
        ownership_type <> 'owned' OR owned_asset_daily_cost IS NOT NULL),
      CONSTRAINT machinery_assets_meter_standard CHECK (
        (meter_unit = 'HOURS' AND standard_fuel_liters_per_hour IS NOT NULL)
        OR (meter_unit = 'KM' AND standard_km_per_liter IS NOT NULL)),
      CONSTRAINT machinery_assets_hourly_needs_hour_meter CHECK (
        rental_billing_basis IS DISTINCT FROM 'HOURLY' OR meter_unit = 'HOURS')
    )
    """,
    # ---- Stream #3 -------------------------------------------------------
    rf"""
    CREATE TABLE public.attendance_staging (
      staging_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      attendance_date           DATE NOT NULL,
      employment_type           VARCHAR(20) NOT NULL
                                CHECK (employment_type IN ('IN_HOUSE_DAILY_WAGE', 'SUBCONTRACTOR')),
      subcontractor_id          VARCHAR(40) NULL,
      trade                     VARCHAR(40) NOT NULL,
      morning_muster_headcount  INTEGER NOT NULL CHECK (morning_muster_headcount >= 0),
      gate_biometric_headcount  INTEGER NULL CHECK (gate_biometric_headcount >= 0),
      wbs_allocated_headcount   INTEGER NOT NULL CHECK (wbs_allocated_headcount >= 0),
      headcount_photo_proof     TEXT NULL,
      shift_hours               NUMERIC(7,2) NOT NULL CHECK (shift_hours > 0 AND shift_hours <= 24),
      section_name              VARCHAR(120) NOT NULL,
      section_id                VARCHAR(40) NULL,
      wbs_code                  VARCHAR(40) NULL,
      "timestamp"               TIMESTAMPTZ NOT NULL,
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING' {STATUS},
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT attendance_staging_sub_matches_type CHECK (
        (employment_type = 'SUBCONTRACTOR') = (subcontractor_id IS NOT NULL))
    )
    """,
    r"CREATE INDEX ix_attendance_staging_project ON public.attendance_staging (project_id, entry_confirmation_status)",
    r"""
    CREATE TABLE public.attendance_register (
      attendance_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id               VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id               UUID NOT NULL UNIQUE,
      attendance_date          DATE NOT NULL,
      employment_type          VARCHAR(20) NOT NULL
                               CHECK (employment_type IN ('IN_HOUSE_DAILY_WAGE', 'SUBCONTRACTOR')),
      subcontractor_id         VARCHAR(40) NULL,
      trade                    VARCHAR(40) NOT NULL,
      morning_muster_headcount INTEGER NOT NULL CHECK (morning_muster_headcount >= 0),
      gate_biometric_headcount INTEGER NULL CHECK (gate_biometric_headcount >= 0),
      wbs_allocated_headcount  INTEGER NOT NULL CHECK (wbs_allocated_headcount >= 0),
      headcount_photo_proof    TEXT NULL,
      shift_hours              NUMERIC(7,2) NOT NULL CHECK (shift_hours > 0 AND shift_hours <= 24),
      section_id               VARCHAR(40) NOT NULL,
      wbs_code                 VARCHAR(40) NULL,
      "timestamp"              TIMESTAMPTZ NOT NULL,
      created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.attendance_staging (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT attendance_register_sub_matches_type CHECK (
        (employment_type = 'SUBCONTRACTOR') = (subcontractor_id IS NOT NULL))
    )
    """,
    r"CREATE INDEX ix_attendance_register_date ON public.attendance_register (project_id, attendance_date)",
    # ---- Stream #4 -------------------------------------------------------
    rf"""
    CREATE TABLE public.machinery_log_staging (
      staging_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      log_date                  DATE NOT NULL,
      asset_id                  VARCHAR(40) NOT NULL REFERENCES public.machinery_assets(asset_id),
      section_name              VARCHAR(120) NOT NULL,
      section_id                VARCHAR(40) NULL,
      start_meter_reading       NUMERIC(12,2) NOT NULL CHECK (start_meter_reading >= 0),
      end_meter_reading         NUMERIC(12,2) NOT NULL CHECK (end_meter_reading >= 0),
      meter_photo               TEXT NULL,
      idle_hours                NUMERIC(7,2) NOT NULL DEFAULT 0 CHECK (idle_hours >= 0),
      breakdown_hours           NUMERIC(7,2) NOT NULL DEFAULT 0 CHECK (breakdown_hours >= 0),
      diesel_issued_liters      NUMERIC(15,3) NOT NULL DEFAULT 0 CHECK (diesel_issued_liters >= 0),
      "timestamp"               TIMESTAMPTZ NOT NULL,
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING' {STATUS},
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      CONSTRAINT machinery_log_staging_meter_not_rolled_back CHECK (end_meter_reading >= start_meter_reading)
    )
    """,
    r"CREATE INDEX ix_machinery_log_staging_project ON public.machinery_log_staging (project_id, entry_confirmation_status)",
    r"""
    CREATE TABLE public.machinery_logs (
      log_id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id           UUID NOT NULL UNIQUE,
      log_date             DATE NOT NULL,
      asset_id             VARCHAR(40) NOT NULL REFERENCES public.machinery_assets(asset_id),
      section_id           VARCHAR(40) NOT NULL,
      start_meter_reading  NUMERIC(12,2) NOT NULL CHECK (start_meter_reading >= 0),
      end_meter_reading    NUMERIC(12,2) NOT NULL CHECK (end_meter_reading >= 0),
      meter_photo          TEXT NULL,
      idle_hours           NUMERIC(7,2) NOT NULL DEFAULT 0 CHECK (idle_hours >= 0),
      breakdown_hours      NUMERIC(7,2) NOT NULL DEFAULT 0 CHECK (breakdown_hours >= 0),
      diesel_issued_liters NUMERIC(15,3) NOT NULL DEFAULT 0 CHECK (diesel_issued_liters >= 0),
      fuel_liters_per_hour NUMERIC(15,2) NULL CHECK (fuel_liters_per_hour >= 0),
      fuel_km_per_liter    NUMERIC(15,2) NULL CHECK (fuel_km_per_liter >= 0),
      fuel_anomaly_flag    BOOLEAN NOT NULL,
      "timestamp"          TIMESTAMPTZ NOT NULL,
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.machinery_log_staging (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      CONSTRAINT machinery_logs_meter_not_rolled_back CHECK (end_meter_reading >= start_meter_reading)
    )
    """,
    r"CREATE INDEX ix_machinery_logs_asset ON public.machinery_logs (project_id, asset_id, log_date)",
]

TABLES = ("trade_wage_rates", "machinery_assets", "attendance_staging", "attendance_register",
          "machinery_log_staging", "machinery_logs")


def upgrade() -> None:
    run(op, TABLES_DDL)
    run(op, project_master_rls("trade_wage_rates"))
    run(op, entity_rls("machinery_assets", ("ADMIN", "DIRECTOR")))
    run(op, staging_rls("attendance_staging"))
    run(op, ledger_rls("attendance_register"))
    run(op, staging_rls("machinery_log_staging"))
    run(op, ledger_rls("machinery_logs"))


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
