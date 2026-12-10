"""Materials (norms, conversions, ABC/EOQ/ROL params), vendors & POs, subcontractors.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""
from alembic import op

from db.migrations.rls import OFFICE_ROLES, entity_rls, procurement_rls, project_master_rls, run

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TABLES_DDL = [
    # --- Material master: inventory-control parameters per priority material ---
    r"""
    CREATE TABLE public.materials (
      project_id                   VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      material_code                VARCHAR(40) NOT NULL,
      material_name                VARCHAR(120) NOT NULL,
      base_material_unit           VARCHAR(10) NOT NULL
                                   CHECK (base_material_unit IN ('BAGS', 'KG', 'TON', 'CUM', 'LITERS')),
      -- ABC classification & priority inputs
      total_project_estimated_qty  NUMERIC(15,3) NOT NULL CHECK (total_project_estimated_qty >= 0),
      unit_purchase_price          NUMERIC(15,2) NOT NULL CHECK (unit_purchase_price >= 0),
      criticality_priority_flag    VARCHAR(6) NOT NULL
                                   CHECK (criticality_priority_flag IN ('HIGH', 'MEDIUM', 'LOW')),
      -- EOQ parameters
      ordering_cost_per_po         NUMERIC(15,2) NOT NULL CHECK (ordering_cost_per_po >= 0),
      holding_cost_per_unit_period NUMERIC(15,2) NULL CHECK (holding_cost_per_unit_period >= 0),
      carrying_cost_pct            NUMERIC(6,3) NULL CHECK (carrying_cost_pct BETWEEN 0 AND 100),
      min_order_qty_moq            NUMERIC(15,3) NOT NULL DEFAULT 0 CHECK (min_order_qty_moq >= 0),
      site_storage_capacity_limit  NUMERIC(15,3) NULL CHECK (site_storage_capacity_limit > 0),
      -- ROL parameters
      avg_lead_time_days           NUMERIC(7,2) NOT NULL CHECK (avg_lead_time_days >= 0),
      max_lead_time_days           NUMERIC(7,2) NOT NULL,
      planned_avg_daily_consumption NUMERIC(15,3) NOT NULL CHECK (planned_avg_daily_consumption >= 0),
      max_daily_consumption        NUMERIC(15,3) NOT NULL,
      safety_stock_days            NUMERIC(7,2) NOT NULL CHECK (safety_stock_days >= 0),
      created_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, material_code),
      CONSTRAINT materials_holding_cost_present
        CHECK (holding_cost_per_unit_period IS NOT NULL OR carrying_cost_pct IS NOT NULL),
      CONSTRAINT materials_lead_time_order CHECK (max_lead_time_days >= avg_lead_time_days),
      CONSTRAINT materials_daily_consumption_order
        CHECK (max_daily_consumption >= planned_avg_daily_consumption)
    )
    """,
    # --- from_unit -> base_material_unit factors (CLAUDE.md translation rule #3) ---
    r"""
    CREATE TABLE public.material_unit_conversions (
      project_id             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      material_code          VARCHAR(40) NOT NULL,
      from_unit              VARCHAR(20) NOT NULL CHECK (from_unit ~ '^[A-Z][A-Z0-9_]*$'),
      unit_conversion_factor NUMERIC(18,6) NOT NULL CHECK (unit_conversion_factor > 0),
      created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, material_code, from_unit),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code)
    )
    """,
    # --- Consumption & wastage norms (BOQ item x material) ---
    r"""
    CREATE TABLE public.material_consumption_norms (
      project_id                    VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      boq_item_code                 VARCHAR(40) NOT NULL,
      material_code                 VARCHAR(40) NOT NULL,
      -- expressed in the material's base_material_unit per one BOQ unit of work
      theoretical_qty_per_unit_work NUMERIC(15,6) NOT NULL CHECK (theoretical_qty_per_unit_work > 0),
      allowable_wastage_pct         NUMERIC(6,3) NOT NULL DEFAULT 0
                                    CHECK (allowable_wastage_pct BETWEEN 0 AND 100),
      rate_analysis_recipe_id       UUID NULL REFERENCES public.rate_analysis_recipes(rate_analysis_recipe_id),
      created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, boq_item_code, material_code),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code)
    )
    """,
    # --- Vendors (entity-level) & Purchase Orders (project-level) ---
    r"""
    CREATE TABLE public.vendors (
      vendor_id             VARCHAR(40) PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      vendor_name           VARCHAR(200) NOT NULL,
      gstin                 VARCHAR(15) NOT NULL
                            CHECK (gstin ~ '^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$'),
      credit_days           INTEGER NOT NULL DEFAULT 0 CHECK (credit_days >= 0),
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (entity_or_division_id, gstin)
    )
    """,
    r"""
    CREATE TABLE public.purchase_orders (
      project_id VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      po_number  VARCHAR(40) NOT NULL,
      po_date    DATE NOT NULL,
      vendor_id  VARCHAR(40) NOT NULL REFERENCES public.vendors(vendor_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, po_number)
    )
    """,
    r"""
    CREATE TABLE public.purchase_order_lines (
      project_id    VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      po_number     VARCHAR(40) NOT NULL,
      material_code VARCHAR(40) NOT NULL,
      po_qty        NUMERIC(15,3) NOT NULL CHECK (po_qty > 0),   -- in base_material_unit
      po_unit_rate  NUMERIC(15,2) NOT NULL CHECK (po_unit_rate >= 0),
      created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, po_number, material_code),
      FOREIGN KEY (project_id, po_number) REFERENCES public.purchase_orders (project_id, po_number),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code)
    )
    """,
    # --- Subcontractors (entity-level) + per-project terms and piece rates ---
    r"""
    CREATE TABLE public.subcontractors (
      subcontractor_id      VARCHAR(40) PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      subcontractor_name    VARCHAR(200) NOT NULL,
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    r"""
    CREATE TABLE public.project_subcontractors (
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id     VARCHAR(40) NOT NULL REFERENCES public.subcontractors(subcontractor_id),
      advance_recovery_pct NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (advance_recovery_pct BETWEEN 0 AND 100),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, subcontractor_id)
    )
    """,
    r"""
    CREATE TABLE public.subcontractor_work_rates (
      project_id       VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id VARCHAR(40) NOT NULL,
      boq_item_code    VARCHAR(40) NOT NULL,
      piece_rate       NUMERIC(15,2) NOT NULL CHECK (piece_rate >= 0),
      created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, subcontractor_id, boq_item_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code)
    )
    """,
]

PROJECT_MASTERS = ("materials", "material_unit_conversions", "material_consumption_norms",
                   "project_subcontractors", "subcontractor_work_rates")
DROP_ORDER = ("subcontractor_work_rates", "project_subcontractors", "subcontractors",
              "purchase_order_lines", "purchase_orders", "vendors",
              "material_consumption_norms", "material_unit_conversions", "materials")


def upgrade() -> None:
    run(op, TABLES_DDL)
    for t in PROJECT_MASTERS:
        run(op, project_master_rls(t))
    for t in ("purchase_orders", "purchase_order_lines"):
        run(op, procurement_rls(t))
    for t in ("vendors", "subcontractors"):
        run(op, entity_rls(t, OFFICE_ROLES))


def downgrade() -> None:
    for t in DROP_ORDER:
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
