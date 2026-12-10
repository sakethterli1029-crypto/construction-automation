"""Stream #2 Material Inward & Consumption: PENDING staging -> locked ledgers.

Duplicate gate challans are blocked at the DB level on
(project_id, vendor_id, challan_no). Every ledger row stores the
unit_conversion_factor applied and the normalized base-unit quantity.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""
from alembic import op

from db.migrations.rls import ledger_rls, run, staging_rls

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES_DDL = [
    # weighbridge_net_weight is always recorded in KG (converted via the material's KG factor).
    r"""
    CREATE TABLE public.material_inward_staging (
      staging_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      challan_no                VARCHAR(60) NOT NULL,
      vendor_id                 VARCHAR(40) NOT NULL REFERENCES public.vendors(vendor_id),
      po_number                 VARCHAR(40) NULL,
      material_code             VARCHAR(40) NOT NULL,
      qty_received              NUMERIC(15,3) NULL CHECK (qty_received > 0),
      unit                      VARCHAR(20) NULL,
      weighbridge_net_weight    NUMERIC(15,3) NULL CHECK (weighbridge_net_weight > 0),
      fuel_rate_per_liter       NUMERIC(15,2) NULL CHECK (fuel_rate_per_liter >= 0),
      delivery_timestamp        TIMESTAMPTZ NOT NULL,
      challan_photo             TEXT NULL,
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                                CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, po_number) REFERENCES public.purchase_orders (project_id, po_number),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      CONSTRAINT material_inward_staging_has_qty
        CHECK (qty_received IS NOT NULL OR weighbridge_net_weight IS NOT NULL),
      CONSTRAINT material_inward_staging_qty_has_unit CHECK (qty_received IS NULL OR unit IS NOT NULL)
    )
    """,
    # A REJECTED staging row frees its challan so a corrected entry can be resubmitted.
    r"""
    CREATE UNIQUE INDEX uq_material_inward_staging_live_challan
      ON public.material_inward_staging (project_id, vendor_id, challan_no)
      WHERE entry_confirmation_status <> 'REJECTED'
    """,
    r"""
    CREATE TABLE public.material_receipts (
      receipt_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id             UUID NOT NULL UNIQUE,
      challan_no             VARCHAR(60) NOT NULL,
      vendor_id              VARCHAR(40) NOT NULL REFERENCES public.vendors(vendor_id),
      po_number              VARCHAR(40) NULL,
      material_code          VARCHAR(40) NOT NULL,
      qty_received           NUMERIC(15,3) NULL CHECK (qty_received > 0),
      unit                   VARCHAR(20) NULL,
      weighbridge_net_weight NUMERIC(15,3) NULL CHECK (weighbridge_net_weight > 0),
      fuel_rate_per_liter    NUMERIC(15,2) NULL CHECK (fuel_rate_per_liter >= 0),
      delivery_timestamp     TIMESTAMPTZ NOT NULL,
      challan_photo          TEXT NULL,
      unit_conversion_factor NUMERIC(18,6) NOT NULL CHECK (unit_conversion_factor > 0),
      received_qty_base_unit NUMERIC(15,3) NOT NULL CHECK (received_qty_base_unit > 0),
      created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT uq_material_receipts_challan UNIQUE (project_id, vendor_id, challan_no),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.material_inward_staging (project_id, staging_id),
      FOREIGN KEY (project_id, po_number) REFERENCES public.purchase_orders (project_id, po_number),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      CONSTRAINT material_receipts_has_qty
        CHECK (qty_received IS NOT NULL OR weighbridge_net_weight IS NOT NULL),
      CONSTRAINT material_receipts_qty_has_unit CHECK (qty_received IS NULL OR unit IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_material_receipts_material ON public.material_receipts (project_id, material_code)",
    r"""
    CREATE TABLE public.material_issue_staging (
      staging_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      material_code             VARCHAR(40) NOT NULL,
      section_name              VARCHAR(120) NOT NULL,   -- raw text as typed on WhatsApp
      section_id                VARCHAR(40) NULL,
      wbs_code                  VARCHAR(40) NULL,
      qty_issued_or_consumed    NUMERIC(15,3) NOT NULL CHECK (qty_issued_or_consumed > 0),
      unit                      VARCHAR(20) NOT NULL,
      "timestamp"               TIMESTAMPTZ NOT NULL,
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                                CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code)
    )
    """,
    r"CREATE INDEX ix_material_issue_staging_project ON public.material_issue_staging (project_id, entry_confirmation_status)",
    r"""
    CREATE TABLE public.material_issues (
      issue_id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id             UUID NOT NULL UNIQUE,
      material_code          VARCHAR(40) NOT NULL,
      section_id             VARCHAR(40) NOT NULL,
      wbs_code               VARCHAR(40) NULL,
      qty_issued_or_consumed NUMERIC(15,3) NOT NULL CHECK (qty_issued_or_consumed > 0),
      unit                   VARCHAR(20) NOT NULL,
      unit_conversion_factor NUMERIC(18,6) NOT NULL CHECK (unit_conversion_factor > 0),
      issued_qty_base_unit   NUMERIC(15,3) NOT NULL CHECK (issued_qty_base_unit > 0),
      "timestamp"            TIMESTAMPTZ NOT NULL,
      created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, staging_id) REFERENCES public.material_issue_staging (project_id, staging_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code)
    )
    """,
    r"CREATE INDEX ix_material_issues_material ON public.material_issues (project_id, material_code)",
]


def upgrade() -> None:
    run(op, TABLES_DDL)
    run(op, staging_rls("material_inward_staging"))
    run(op, ledger_rls("material_receipts"))
    run(op, staging_rls("material_issue_staging"))
    run(op, ledger_rls("material_issues"))


def downgrade() -> None:
    for t in ("material_issues", "material_issue_staging", "material_receipts", "material_inward_staging"):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
