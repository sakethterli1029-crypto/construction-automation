"""Core masters: entity limits, projects, users, BOQ, sections, WBS + RLS helpers.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""
from alembic import op

from db.migrations.rls import (
    CURRENT_UID, MEMBER, SAME_ENTITY, OFFICE_ROLES, entity_rls, has_role,
    lock_down, policy, project_master_rls, run,
)

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES_DDL = [
    # --- Corporate Credit & Guarantee Limits (entity-wide) ---
    r"""
    CREATE TABLE public.entity_credit_limits (
      entity_or_division_id   VARCHAR(40) PRIMARY KEY,
      sanctioned_bg_limit     NUMERIC(15,2) NOT NULL CHECK (sanctioned_bg_limit >= 0),
      sanctioned_cc_od_limit  NUMERIC(15,2) NOT NULL CHECK (sanctioned_cc_od_limit >= 0),
      active_tender_bid_value NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (active_tender_bid_value >= 0),
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    # --- Future Rate Analysis module: FK target stub only (CLAUDE.md section 4) ---
    r"""
    CREATE TABLE public.rate_analysis_recipes (
      rate_analysis_recipe_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      entity_or_division_id   VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    # --- Project & Contract Master ---
    r"""
    CREATE TABLE public.projects (
      project_id                     VARCHAR(40) PRIMARY KEY,
      entity_or_division_id          VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      project_name                   VARCHAR(200) NOT NULL,
      client_name                    VARCHAR(200) NOT NULL,
      client_category                VARCHAR(20) NOT NULL
                                     CHECK (client_category IN ('GOVT_PSU', 'PRIVATE_COMMERCIAL')),
      contract_value                 NUMERIC(15,2) NOT NULL CHECK (contract_value > 0),
      start_date                     DATE NOT NULL,
      planned_duration_days          INTEGER NOT NULL CHECK (planned_duration_days > 0),
      budget_at_completion           NUMERIC(15,2) NOT NULL CHECK (budget_at_completion > 0),
      client_payment_credit_days     INTEGER NOT NULL CHECK (client_payment_credit_days >= 0),
      client_advance_recovery_pct    NUMERIC(6,3) NOT NULL DEFAULT 0
                                     CHECK (client_advance_recovery_pct BETWEEN 0 AND 100),
      defect_liability_period_months INTEGER NOT NULL CHECK (defect_liability_period_months >= 0),
      tds_pct                        NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (tds_pct BETWEEN 0 AND 100),
      gst_tds_pct                    NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (gst_tds_pct BETWEEN 0 AND 100),
      bocw_cess_pct                  NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (bocw_cess_pct BETWEEN 0 AND 100),
      created_at                     TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    # --- User Roles & Thresholds (+ WhatsApp allow-list columns) ---
    r"""
    CREATE TABLE public.user_roles (
      user_id               UUID PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      full_name             VARCHAR(120) NOT NULL,
      role                  VARCHAR(20) NOT NULL CHECK (role IN (
                              'DIRECTOR', 'ADMIN', 'BILLING_ENGINEER',
                              'SITE_ENGINEER', 'STOREKEEPER', 'SUPERVISOR', 'OPERATOR')),
      approval_limit_inr    NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (approval_limit_inr >= 0),
      whatsapp_phone_e164   VARCHAR(16) NOT NULL UNIQUE
                            CHECK (whatsapp_phone_e164 ~ '^\+[1-9][0-9]{7,14}$'),
      is_active             BOOLEAN NOT NULL DEFAULT true,
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT user_roles_field_roles_no_approval_limit CHECK (
        role NOT IN ('SITE_ENGINEER', 'STOREKEEPER', 'SUPERVISOR', 'OPERATOR')
        OR approval_limit_inr = 0)
    )
    """,
    r"""
    CREATE TABLE public.user_project_assignments (
      user_id    UUID NOT NULL REFERENCES public.user_roles(user_id),
      project_id VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (user_id, project_id)
    )
    """,
    r"CREATE INDEX ix_user_project_assignments_project ON public.user_project_assignments (project_id)",
    # --- Master BOQ & Rate Schedule ---
    r"""
    CREATE TABLE public.master_boq (
      project_id              VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      boq_item_code           VARCHAR(40) NOT NULL,
      item_description        TEXT NOT NULL,
      unit                    VARCHAR(20) NOT NULL,
      contracted_qty          NUMERIC(15,3) NOT NULL CHECK (contracted_qty > 0),
      unit_rate               NUMERIC(15,2) NOT NULL CHECK (unit_rate >= 0),
      -- 12 and 28 kept for legacy (pre GST 2.0) contracts; 40 is the new demerit slab.
      gst_slab                NUMERIC(6,3) NOT NULL CHECK (gst_slab IN (0, 5, 12, 18, 28, 40)),
      retention_pct           NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (retention_pct BETWEEN 0 AND 100),
      rate_analysis_recipe_id UUID NULL REFERENCES public.rate_analysis_recipes(rate_analysis_recipe_id),
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, boq_item_code)
    )
    """,
    # --- Custom Section / Location Directory (self-named) ---
    r"""
    CREATE TABLE public.custom_sections (
      project_id        VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      section_id        VARCHAR(40) NOT NULL,
      section_name      VARCHAR(80) NOT NULL,
      parent_section_id VARCHAR(40) NULL,
      created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, section_id),
      UNIQUE (project_id, section_name),
      FOREIGN KEY (project_id, parent_section_id)
        REFERENCES public.custom_sections (project_id, section_id),
      CHECK (parent_section_id IS NULL OR parent_section_id <> section_id)
    )
    """,
    r"""
    CREATE TABLE public.section_boq_allocations (
      project_id                   VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      section_id                   VARCHAR(40) NOT NULL,
      boq_item_code                VARCHAR(40) NOT NULL,
      section_allocated_qty_ceiling NUMERIC(15,3) NOT NULL CHECK (section_allocated_qty_ceiling > 0),
      created_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, section_id, boq_item_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code)
    )
    """,
    # --- Baseline WBS & Schedule ---
    r"""
    CREATE TABLE public.wbs_activities (
      project_id          VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      wbs_code            VARCHAR(40) NOT NULL,
      activity_name       VARCHAR(200) NOT NULL,
      section_id          VARCHAR(40) NOT NULL,
      boq_item_code       VARCHAR(40) NULL,
      planned_start_date  DATE NOT NULL,
      planned_end_date    DATE NOT NULL,
      -- Activity's total planned value (INR, cost basis); time-phased in Slice 2.
      planned_value_curve NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (planned_value_curve >= 0),
      created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, wbs_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      CHECK (planned_end_date >= planned_start_date)
    )
    """,
    r"""
    CREATE TABLE public.wbs_dependencies (
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      wbs_code             VARCHAR(40) NOT NULL,
      predecessor_wbs_code VARCHAR(40) NOT NULL,
      dependency_type      VARCHAR(2) NOT NULL CHECK (dependency_type IN ('FS', 'SS', 'FF')),
      lag_days             INTEGER NOT NULL DEFAULT 0,
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, wbs_code, predecessor_wbs_code),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      FOREIGN KEY (project_id, predecessor_wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      CHECK (wbs_code <> predecessor_wbs_code)
    )
    """,
]

# RLS helper functions. SECURITY DEFINER so they can read user_roles without
# recursing through user_roles' own RLS; search_path pinned to '' (all names
# fully qualified). Only *active* users count.
HELPER_FUNCTIONS = [
    r"""
    CREATE FUNCTION private.app_user_role() RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT u.role FROM public.user_roles u
      WHERE u.user_id = (SELECT auth.uid()) AND u.is_active
    $fn$
    """,
    r"""
    CREATE FUNCTION private.user_entity_id() RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT u.entity_or_division_id FROM public.user_roles u
      WHERE u.user_id = (SELECT auth.uid()) AND u.is_active
    $fn$
    """,
    r"""
    CREATE FUNCTION private.has_role(p_roles text[]) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT COALESCE((SELECT private.app_user_role()) = ANY (p_roles), false)
    $fn$
    """,
    r"""
    CREATE FUNCTION private.is_project_member(p_project_id text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT EXISTS (
        SELECT 1 FROM public.user_roles u
        WHERE u.user_id = (SELECT auth.uid())
          AND u.is_active
          AND (
            EXISTS (SELECT 1 FROM public.user_project_assignments a
                    WHERE a.user_id = u.user_id AND a.project_id = p_project_id)
            OR (u.role = 'DIRECTOR' AND EXISTS (
                  SELECT 1 FROM public.projects p
                  WHERE p.project_id = p_project_id
                    AND p.entity_or_division_id = u.entity_or_division_id))
          )
      )
    $fn$
    """,
]
FUNCTION_SIGNATURES = [
    "private.app_user_role()",
    "private.user_entity_id()",
    "private.has_role(text[])",
    "private.is_project_member(text)",
]

DIRECTOR = has_role(("DIRECTOR",))
ADMIN_OR_DIRECTOR = has_role(("ADMIN", "DIRECTOR"))


def _function_grants():
    stmts = ["GRANT USAGE ON SCHEMA private TO authenticated"]
    for sig in FUNCTION_SIGNATURES:
        stmts.append(f"REVOKE ALL ON FUNCTION {sig} FROM PUBLIC, anon")
        stmts.append(f"GRANT EXECUTE ON FUNCTION {sig} TO authenticated")
    return stmts


def _projects_rls():
    t = "projects"
    return lock_down(t, ("SELECT", "INSERT", "UPDATE")) + [
        policy(t, "select_member", "SELECT", using=MEMBER),
        policy(t, "insert_director", "INSERT", check=f"{DIRECTOR} AND {SAME_ENTITY}"),
        policy(t, "update_director", "UPDATE",
               using=f"{DIRECTOR} AND {MEMBER}",
               check=f"{DIRECTOR} AND {MEMBER} AND {SAME_ENTITY}"),
    ]


def _user_roles_rls():
    t = "user_roles"
    # ADMIN may manage non-director users of the same entity but never their own row.
    no_self_escalation = f"({DIRECTOR} OR (role <> 'DIRECTOR' AND user_id <> {CURRENT_UID}))"
    writer = f"{ADMIN_OR_DIRECTOR} AND {SAME_ENTITY} AND {no_self_escalation}"
    return lock_down(t, ("SELECT", "INSERT", "UPDATE")) + [
        policy(t, "select_self_or_admin", "SELECT",
               using=f"user_id = {CURRENT_UID} OR ({ADMIN_OR_DIRECTOR} AND {SAME_ENTITY})"),
        policy(t, "insert_admin", "INSERT", check=writer),
        policy(t, "update_admin", "UPDATE", using=writer, check=writer),
    ]


def _assignments_rls():
    t = "user_project_assignments"
    return lock_down(t, ("SELECT", "INSERT", "DELETE")) + [
        policy(t, "select_self_or_office", "SELECT",
               using=f"user_id = {CURRENT_UID} OR ({has_role(OFFICE_ROLES)} AND {MEMBER})"),
        policy(t, "insert_admin", "INSERT", check=f"{ADMIN_OR_DIRECTOR} AND {MEMBER}"),
        policy(t, "delete_admin", "DELETE", using=f"{ADMIN_OR_DIRECTOR} AND {MEMBER}"),
    ]


def upgrade() -> None:
    run(op, TABLES_DDL)
    run(op, HELPER_FUNCTIONS)
    run(op, _function_grants())
    run(op, entity_rls("entity_credit_limits", ("DIRECTOR",)))
    run(op, entity_rls("rate_analysis_recipes", ("DIRECTOR",)))
    run(op, _projects_rls())
    run(op, _user_roles_rls())
    run(op, _assignments_rls())
    for t in ("master_boq", "custom_sections", "section_boq_allocations",
              "wbs_activities", "wbs_dependencies"):
        run(op, project_master_rls(t))


def downgrade() -> None:
    for t in ("wbs_dependencies", "wbs_activities", "section_boq_allocations",
              "custom_sections", "master_boq", "user_project_assignments"):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
    # Policies on these tables reference the helpers: drop tables first.
    for t in ("user_roles", "projects", "rate_analysis_recipes", "entity_credit_limits"):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
    for sig in reversed(FUNCTION_SIGNATURES):
        op.execute(f"DROP FUNCTION IF EXISTS {sig}")
    op.execute("REVOKE USAGE ON SCHEMA private FROM authenticated")
