-- GENERATED FILE: do not edit by hand.
-- Source of truth: db/migrations/versions/*.py (Alembic).
-- Regenerate with: alembic upgrade head --sql > db/schema.sql (then re-add this header)

BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001

CREATE SCHEMA IF NOT EXISTS private;

REVOKE ALL ON SCHEMA private FROM PUBLIC;

CREATE OR REPLACE FUNCTION private.block_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $fn$
BEGIN
  RAISE EXCEPTION USING
    ERRCODE = 'restrict_violation',
    MESSAGE = 'public.' || TG_TABLE_NAME || ' is an immutable Day-0 cutover anchor; '
              || TG_OP || ' is not allowed';
END
$fn$;

REVOKE ALL ON FUNCTION private.block_mutation() FROM PUBLIC;

ALTER TABLE public.alembic_version ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.alembic_version FROM PUBLIC, anon, authenticated;

INSERT INTO alembic_version (version_num) VALUES ('0001') RETURNING alembic_version.version_num;

COMMIT;

BEGIN;

-- Running upgrade 0001 -> 0002

CREATE TABLE public.entity_credit_limits (
      entity_or_division_id   VARCHAR(40) PRIMARY KEY,
      sanctioned_bg_limit     NUMERIC(15,2) NOT NULL CHECK (sanctioned_bg_limit >= 0),
      sanctioned_cc_od_limit  NUMERIC(15,2) NOT NULL CHECK (sanctioned_cc_od_limit >= 0),
      active_tender_bid_value NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (active_tender_bid_value >= 0),
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
    );

CREATE TABLE public.rate_analysis_recipes (
      rate_analysis_recipe_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      entity_or_division_id   VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
    );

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
    );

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
    );

CREATE TABLE public.user_project_assignments (
      user_id    UUID NOT NULL REFERENCES public.user_roles(user_id),
      project_id VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (user_id, project_id)
    );

CREATE INDEX ix_user_project_assignments_project ON public.user_project_assignments (project_id);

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
    );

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
    );

CREATE TABLE public.section_boq_allocations (
      project_id                   VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      section_id                   VARCHAR(40) NOT NULL,
      boq_item_code                VARCHAR(40) NOT NULL,
      section_allocated_qty_ceiling NUMERIC(15,3) NOT NULL CHECK (section_allocated_qty_ceiling > 0),
      created_at                   TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, section_id, boq_item_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code)
    );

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
    );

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
    );

CREATE FUNCTION private.app_user_role() RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT u.role FROM public.user_roles u
      WHERE u.user_id = (SELECT auth.uid()) AND u.is_active
    $fn$;

CREATE FUNCTION private.user_entity_id() RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT u.entity_or_division_id FROM public.user_roles u
      WHERE u.user_id = (SELECT auth.uid()) AND u.is_active
    $fn$;

CREATE FUNCTION private.has_role(p_roles text[]) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = '' AS $fn$
      SELECT COALESCE((SELECT private.app_user_role()) = ANY (p_roles), false)
    $fn$;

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
    $fn$;

GRANT USAGE ON SCHEMA private TO authenticated;

REVOKE ALL ON FUNCTION private.app_user_role() FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION private.app_user_role() TO authenticated;

REVOKE ALL ON FUNCTION private.user_entity_id() FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION private.user_entity_id() TO authenticated;

REVOKE ALL ON FUNCTION private.has_role(text[]) FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION private.has_role(text[]) TO authenticated;

REVOKE ALL ON FUNCTION private.is_project_member(text) FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION private.is_project_member(text) TO authenticated;

ALTER TABLE public.entity_credit_limits ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.entity_credit_limits FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.entity_credit_limits TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.entity_credit_limits TO service_role;

CREATE POLICY entity_credit_limits_select_same_entity ON public.entity_credit_limits AS PERMISSIVE FOR SELECT TO authenticated USING (entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY entity_credit_limits_insert_entity_writer ON public.entity_credit_limits AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY entity_credit_limits_update_entity_writer ON public.entity_credit_limits AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())) WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

ALTER TABLE public.rate_analysis_recipes ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.rate_analysis_recipes FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.rate_analysis_recipes TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.rate_analysis_recipes TO service_role;

CREATE POLICY rate_analysis_recipes_select_same_entity ON public.rate_analysis_recipes AS PERMISSIVE FOR SELECT TO authenticated USING (entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY rate_analysis_recipes_insert_entity_writer ON public.rate_analysis_recipes AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY rate_analysis_recipes_update_entity_writer ON public.rate_analysis_recipes AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())) WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

ALTER TABLE public.projects ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.projects FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.projects TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.projects TO service_role;

CREATE POLICY projects_select_member ON public.projects AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY projects_insert_director ON public.projects AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY projects_update_director ON public.projects AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND private.is_project_member(project_id) AND entity_or_division_id = (SELECT private.user_entity_id()));

ALTER TABLE public.user_roles ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.user_roles FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.user_roles TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.user_roles TO service_role;

CREATE POLICY user_roles_select_self_or_admin ON public.user_roles AS PERMISSIVE FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()) OR ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())));

CREATE POLICY user_roles_insert_admin ON public.user_roles AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()) AND ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) OR (role <> 'DIRECTOR' AND user_id <> (SELECT auth.uid()))));

CREATE POLICY user_roles_update_admin ON public.user_roles AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()) AND ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) OR (role <> 'DIRECTOR' AND user_id <> (SELECT auth.uid())))) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()) AND ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) OR (role <> 'DIRECTOR' AND user_id <> (SELECT auth.uid()))));

ALTER TABLE public.user_project_assignments ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.user_project_assignments FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, DELETE ON public.user_project_assignments TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.user_project_assignments TO service_role;

CREATE POLICY user_project_assignments_select_self_or_office ON public.user_project_assignments AS PERMISSIVE FOR SELECT TO authenticated USING (user_id = (SELECT auth.uid()) OR ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)));

CREATE POLICY user_project_assignments_insert_admin ON public.user_project_assignments AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY user_project_assignments_delete_admin ON public.user_project_assignments AS PERMISSIVE FOR DELETE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.master_boq ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.master_boq FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.master_boq TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.master_boq TO service_role;

CREATE POLICY master_boq_select_member ON public.master_boq AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY master_boq_insert_master_editor ON public.master_boq AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY master_boq_update_master_editor ON public.master_boq AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.custom_sections ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.custom_sections FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.custom_sections TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.custom_sections TO service_role;

CREATE POLICY custom_sections_select_member ON public.custom_sections AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY custom_sections_insert_master_editor ON public.custom_sections AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY custom_sections_update_master_editor ON public.custom_sections AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.section_boq_allocations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.section_boq_allocations FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.section_boq_allocations TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.section_boq_allocations TO service_role;

CREATE POLICY section_boq_allocations_select_member ON public.section_boq_allocations AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY section_boq_allocations_insert_master_editor ON public.section_boq_allocations AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY section_boq_allocations_update_master_editor ON public.section_boq_allocations AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.wbs_activities ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.wbs_activities FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.wbs_activities TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.wbs_activities TO service_role;

CREATE POLICY wbs_activities_select_member ON public.wbs_activities AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY wbs_activities_insert_master_editor ON public.wbs_activities AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY wbs_activities_update_master_editor ON public.wbs_activities AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.wbs_dependencies ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.wbs_dependencies FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.wbs_dependencies TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.wbs_dependencies TO service_role;

CREATE POLICY wbs_dependencies_select_member ON public.wbs_dependencies AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY wbs_dependencies_insert_master_editor ON public.wbs_dependencies AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY wbs_dependencies_update_master_editor ON public.wbs_dependencies AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0002' WHERE alembic_version.version_num = '0001';

COMMIT;

BEGIN;

-- Running upgrade 0002 -> 0003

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
    );

CREATE TABLE public.material_unit_conversions (
      project_id             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      material_code          VARCHAR(40) NOT NULL,
      from_unit              VARCHAR(20) NOT NULL CHECK (from_unit ~ '^[A-Z][A-Z0-9_]*$'),
      unit_conversion_factor NUMERIC(18,6) NOT NULL CHECK (unit_conversion_factor > 0),
      created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, material_code, from_unit),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code)
    );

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
    );

CREATE TABLE public.vendors (
      vendor_id             VARCHAR(40) PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      vendor_name           VARCHAR(200) NOT NULL,
      gstin                 VARCHAR(15) NOT NULL
                            CHECK (gstin ~ '^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$'),
      credit_days           INTEGER NOT NULL DEFAULT 0 CHECK (credit_days >= 0),
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (entity_or_division_id, gstin)
    );

CREATE TABLE public.purchase_orders (
      project_id VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      po_number  VARCHAR(40) NOT NULL,
      po_date    DATE NOT NULL,
      vendor_id  VARCHAR(40) NOT NULL REFERENCES public.vendors(vendor_id),
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, po_number)
    );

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
    );

CREATE TABLE public.subcontractors (
      subcontractor_id      VARCHAR(40) PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      subcontractor_name    VARCHAR(200) NOT NULL,
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
    );

CREATE TABLE public.project_subcontractors (
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id     VARCHAR(40) NOT NULL REFERENCES public.subcontractors(subcontractor_id),
      advance_recovery_pct NUMERIC(6,3) NOT NULL DEFAULT 0 CHECK (advance_recovery_pct BETWEEN 0 AND 100),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, subcontractor_id)
    );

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
    );

ALTER TABLE public.materials ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.materials FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.materials TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.materials TO service_role;

CREATE POLICY materials_select_member ON public.materials AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY materials_insert_master_editor ON public.materials AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY materials_update_master_editor ON public.materials AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.material_unit_conversions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.material_unit_conversions FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.material_unit_conversions TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.material_unit_conversions TO service_role;

CREATE POLICY material_unit_conversions_select_member ON public.material_unit_conversions AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY material_unit_conversions_insert_master_editor ON public.material_unit_conversions AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY material_unit_conversions_update_master_editor ON public.material_unit_conversions AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.material_consumption_norms ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.material_consumption_norms FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.material_consumption_norms TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.material_consumption_norms TO service_role;

CREATE POLICY material_consumption_norms_select_member ON public.material_consumption_norms AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY material_consumption_norms_insert_master_editor ON public.material_consumption_norms AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY material_consumption_norms_update_master_editor ON public.material_consumption_norms AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.project_subcontractors ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.project_subcontractors FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.project_subcontractors TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.project_subcontractors TO service_role;

CREATE POLICY project_subcontractors_select_member ON public.project_subcontractors AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY project_subcontractors_insert_master_editor ON public.project_subcontractors AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY project_subcontractors_update_master_editor ON public.project_subcontractors AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.subcontractor_work_rates ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.subcontractor_work_rates FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.subcontractor_work_rates TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.subcontractor_work_rates TO service_role;

CREATE POLICY subcontractor_work_rates_select_member ON public.subcontractor_work_rates AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY subcontractor_work_rates_insert_master_editor ON public.subcontractor_work_rates AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY subcontractor_work_rates_update_master_editor ON public.subcontractor_work_rates AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.purchase_orders ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.purchase_orders FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.purchase_orders TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.purchase_orders TO service_role;

CREATE POLICY purchase_orders_select_member ON public.purchase_orders AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY purchase_orders_insert_office ON public.purchase_orders AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY purchase_orders_update_office ON public.purchase_orders AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.purchase_order_lines ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.purchase_order_lines FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.purchase_order_lines TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.purchase_order_lines TO service_role;

CREATE POLICY purchase_order_lines_select_member ON public.purchase_order_lines AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY purchase_order_lines_insert_office ON public.purchase_order_lines AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY purchase_order_lines_update_office ON public.purchase_order_lines AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.vendors ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.vendors FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.vendors TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.vendors TO service_role;

CREATE POLICY vendors_select_same_entity ON public.vendors AS PERMISSIVE FOR SELECT TO authenticated USING (entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY vendors_insert_entity_writer ON public.vendors AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY vendors_update_entity_writer ON public.vendors AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

ALTER TABLE public.subcontractors ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.subcontractors FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.subcontractors TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.subcontractors TO service_role;

CREATE POLICY subcontractors_select_same_entity ON public.subcontractors AS PERMISSIVE FOR SELECT TO authenticated USING (entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY subcontractors_insert_entity_writer ON public.subcontractors AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY subcontractors_update_entity_writer ON public.subcontractors AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

UPDATE alembic_version SET version_num='0003' WHERE alembic_version.version_num = '0002';

COMMIT;

BEGIN;

-- Running upgrade 0003 -> 0004

CREATE TABLE public.cutover_project_baseline (
      project_id                     VARCHAR(40) PRIMARY KEY REFERENCES public.projects(project_id),
      cutover_date                   DATE NOT NULL,
      opening_billed_amount          NUMERIC(15,2) NOT NULL CHECK (opening_billed_amount >= 0),
      opening_actual_cost_spent      NUMERIC(15,2) NOT NULL CHECK (opening_actual_cost_spent >= 0),
      opening_locked_retention       NUMERIC(15,2) NOT NULL CHECK (opening_locked_retention >= 0),
      opening_client_advance_balance NUMERIC(15,2) NOT NULL CHECK (opening_client_advance_balance >= 0),
      created_at                     TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT cutover_retention_within_billed CHECK (opening_locked_retention <= opening_billed_amount)
    );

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
    );

CREATE TABLE public.cutover_material_baseline (
      project_id        VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      material_code     VARCHAR(40) NOT NULL,
      opening_stock_qty NUMERIC(15,3) NOT NULL CHECK (opening_stock_qty >= 0),  -- base_material_unit
      created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, material_code),
      FOREIGN KEY (project_id) REFERENCES public.cutover_project_baseline (project_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code)
    );

CREATE TABLE public.cutover_subcontractor_baseline (
      project_id                    VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id              VARCHAR(40) NOT NULL,
      opening_subcontractor_advance NUMERIC(15,2) NOT NULL CHECK (opening_subcontractor_advance >= 0),
      created_at                    TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, subcontractor_id),
      FOREIGN KEY (project_id) REFERENCES public.cutover_project_baseline (project_id),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id)
    );

CREATE TRIGGER trg_cutover_project_baseline_immutable BEFORE UPDATE OR DELETE ON public.cutover_project_baseline FOR EACH ROW EXECUTE FUNCTION private.block_mutation();

CREATE TRIGGER trg_cutover_project_baseline_no_truncate BEFORE TRUNCATE ON public.cutover_project_baseline FOR EACH STATEMENT EXECUTE FUNCTION private.block_mutation();

ALTER TABLE public.cutover_project_baseline ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.cutover_project_baseline FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT ON public.cutover_project_baseline TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.cutover_project_baseline TO service_role;

CREATE POLICY cutover_project_baseline_select_member ON public.cutover_project_baseline AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY cutover_project_baseline_insert_master_editor ON public.cutover_project_baseline AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE TRIGGER trg_cutover_section_boq_baseline_immutable BEFORE UPDATE OR DELETE ON public.cutover_section_boq_baseline FOR EACH ROW EXECUTE FUNCTION private.block_mutation();

CREATE TRIGGER trg_cutover_section_boq_baseline_no_truncate BEFORE TRUNCATE ON public.cutover_section_boq_baseline FOR EACH STATEMENT EXECUTE FUNCTION private.block_mutation();

ALTER TABLE public.cutover_section_boq_baseline ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.cutover_section_boq_baseline FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT ON public.cutover_section_boq_baseline TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.cutover_section_boq_baseline TO service_role;

CREATE POLICY cutover_section_boq_baseline_select_member ON public.cutover_section_boq_baseline AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY cutover_section_boq_baseline_insert_master_editor ON public.cutover_section_boq_baseline AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE TRIGGER trg_cutover_material_baseline_immutable BEFORE UPDATE OR DELETE ON public.cutover_material_baseline FOR EACH ROW EXECUTE FUNCTION private.block_mutation();

CREATE TRIGGER trg_cutover_material_baseline_no_truncate BEFORE TRUNCATE ON public.cutover_material_baseline FOR EACH STATEMENT EXECUTE FUNCTION private.block_mutation();

ALTER TABLE public.cutover_material_baseline ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.cutover_material_baseline FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT ON public.cutover_material_baseline TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.cutover_material_baseline TO service_role;

CREATE POLICY cutover_material_baseline_select_member ON public.cutover_material_baseline AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY cutover_material_baseline_insert_master_editor ON public.cutover_material_baseline AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE TRIGGER trg_cutover_subcontractor_baseline_immutable BEFORE UPDATE OR DELETE ON public.cutover_subcontractor_baseline FOR EACH ROW EXECUTE FUNCTION private.block_mutation();

CREATE TRIGGER trg_cutover_subcontractor_baseline_no_truncate BEFORE TRUNCATE ON public.cutover_subcontractor_baseline FOR EACH STATEMENT EXECUTE FUNCTION private.block_mutation();

ALTER TABLE public.cutover_subcontractor_baseline ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.cutover_subcontractor_baseline FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT ON public.cutover_subcontractor_baseline TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.cutover_subcontractor_baseline TO service_role;

CREATE POLICY cutover_subcontractor_baseline_select_member ON public.cutover_subcontractor_baseline AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY cutover_subcontractor_baseline_insert_master_editor ON public.cutover_subcontractor_baseline AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0004' WHERE alembic_version.version_num = '0003';

COMMIT;

BEGIN;

-- Running upgrade 0004 -> 0005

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
      gps_coords                VARCHAR(40) NULL CHECK (gps_coords ~ '^-?[0-9]{1,2}([.][0-9]+)?,[ ]?-?[0-9]{1,3}([.][0-9]+)?$'),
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
    );

CREATE INDEX ix_work_done_staging_project ON public.work_done_staging (project_id, entry_confirmation_status);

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
    );

CREATE INDEX ix_emb_entries_section_item ON public.emb_entries (project_id, section_id, boq_item_code);

ALTER TABLE public.work_done_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.work_done_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.work_done_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.work_done_staging TO service_role;

CREATE POLICY work_done_staging_select_member ON public.work_done_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY work_done_staging_insert_own_pending ON public.work_done_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY work_done_staging_update_office ON public.work_done_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.emb_entries ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.emb_entries FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.emb_entries TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.emb_entries TO service_role;

CREATE POLICY emb_entries_select_member ON public.emb_entries AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY emb_entries_insert_ledger_writer ON public.emb_entries AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY emb_entries_update_ledger_writer ON public.emb_entries AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0005' WHERE alembic_version.version_num = '0004';

COMMIT;

BEGIN;

-- Running upgrade 0005 -> 0006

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
    );

CREATE UNIQUE INDEX uq_material_inward_staging_live_challan
      ON public.material_inward_staging (project_id, vendor_id, challan_no)
      WHERE entry_confirmation_status <> 'REJECTED';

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
    );

CREATE INDEX ix_material_receipts_material ON public.material_receipts (project_id, material_code);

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
    );

CREATE INDEX ix_material_issue_staging_project ON public.material_issue_staging (project_id, entry_confirmation_status);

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
    );

CREATE INDEX ix_material_issues_material ON public.material_issues (project_id, material_code);

ALTER TABLE public.material_inward_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.material_inward_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.material_inward_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.material_inward_staging TO service_role;

CREATE POLICY material_inward_staging_select_member ON public.material_inward_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY material_inward_staging_insert_own_pending ON public.material_inward_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY material_inward_staging_update_office ON public.material_inward_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.material_receipts ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.material_receipts FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.material_receipts TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.material_receipts TO service_role;

CREATE POLICY material_receipts_select_member ON public.material_receipts AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY material_receipts_insert_ledger_writer ON public.material_receipts AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY material_receipts_update_ledger_writer ON public.material_receipts AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.material_issue_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.material_issue_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.material_issue_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.material_issue_staging TO service_role;

CREATE POLICY material_issue_staging_select_member ON public.material_issue_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY material_issue_staging_insert_own_pending ON public.material_issue_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY material_issue_staging_update_office ON public.material_issue_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.material_issues ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.material_issues FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.material_issues TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.material_issues TO service_role;

CREATE POLICY material_issues_select_member ON public.material_issues AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY material_issues_insert_ledger_writer ON public.material_issues AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY material_issues_update_ledger_writer ON public.material_issues AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0006' WHERE alembic_version.version_num = '0005';

COMMIT;

BEGIN;

-- Running upgrade 0006 -> 0007

CREATE TABLE public.whatsapp_webhook_events (
      message_id         VARCHAR(128) PRIMARY KEY,
      sender_phone_e164  VARCHAR(20) NOT NULL,
      sender_user_id     UUID NULL REFERENCES public.user_roles(user_id),
      project_id         VARCHAR(40) NULL REFERENCES public.projects(project_id),
      message_type       VARCHAR(20) NOT NULL,
      raw_message        JSONB NOT NULL,
      media_storage_path TEXT NULL,
      parsed_draft       JSONB NULL,
      processing_status  VARCHAR(16) NOT NULL DEFAULT 'PROCESSING'
                         CHECK (processing_status IN
                           ('PROCESSING', 'PROCESSED', 'IGNORED_SENDER', 'UNSUPPORTED', 'FAILED')),
      staging_table      VARCHAR(40) NULL,
      staging_id         UUID NULL,
      error_detail       TEXT NULL,
      claimed_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
      processed_at       TIMESTAMPTZ NULL,
      created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
    );

CREATE INDEX ix_whatsapp_webhook_events_sender ON public.whatsapp_webhook_events (sender_user_id, created_at);

ALTER TABLE public.whatsapp_webhook_events ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.whatsapp_webhook_events FROM PUBLIC, anon, authenticated;

GRANT SELECT ON public.whatsapp_webhook_events TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.whatsapp_webhook_events TO service_role;

CREATE POLICY whatsapp_webhook_events_select_sender_or_office ON public.whatsapp_webhook_events AS PERMISSIVE FOR SELECT TO authenticated USING (sender_user_id = (SELECT auth.uid()) OR ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND project_id IS NOT NULL AND private.is_project_member(project_id)));

INSERT INTO storage.buckets (id, name, public)
VALUES ('site-media', 'site-media', false)
ON CONFLICT (id) DO UPDATE SET public = false;

UPDATE alembic_version SET version_num='0007' WHERE alembic_version.version_num = '0006';

COMMIT;

BEGIN;

-- Running upgrade 0007 -> 0008

CREATE TABLE public.trade_wage_rates (
      project_id               VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      trade                    VARCHAR(40) NOT NULL,
      standard_daily_wage_rate NUMERIC(15,2) NOT NULL CHECK (standard_daily_wage_rate > 0),
      created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, trade)
    );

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
    );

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
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING' CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT attendance_staging_sub_matches_type CHECK (
        (employment_type = 'SUBCONTRACTOR') = (subcontractor_id IS NOT NULL))
    );

CREATE INDEX ix_attendance_staging_project ON public.attendance_staging (project_id, entry_confirmation_status);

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
    );

CREATE INDEX ix_attendance_register_date ON public.attendance_register (project_id, attendance_date);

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
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING' CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      CONSTRAINT machinery_log_staging_meter_not_rolled_back CHECK (end_meter_reading >= start_meter_reading)
    );

CREATE INDEX ix_machinery_log_staging_project ON public.machinery_log_staging (project_id, entry_confirmation_status);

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
    );

CREATE INDEX ix_machinery_logs_asset ON public.machinery_logs (project_id, asset_id, log_date);

ALTER TABLE public.trade_wage_rates ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.trade_wage_rates FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.trade_wage_rates TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.trade_wage_rates TO service_role;

CREATE POLICY trade_wage_rates_select_member ON public.trade_wage_rates AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY trade_wage_rates_insert_master_editor ON public.trade_wage_rates AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY trade_wage_rates_update_master_editor ON public.trade_wage_rates AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.machinery_assets ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.machinery_assets FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.machinery_assets TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.machinery_assets TO service_role;

CREATE POLICY machinery_assets_select_same_entity ON public.machinery_assets AS PERMISSIVE FOR SELECT TO authenticated USING (entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY machinery_assets_insert_entity_writer ON public.machinery_assets AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY machinery_assets_update_entity_writer ON public.machinery_assets AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

ALTER TABLE public.attendance_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.attendance_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.attendance_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.attendance_staging TO service_role;

CREATE POLICY attendance_staging_select_member ON public.attendance_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY attendance_staging_insert_own_pending ON public.attendance_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY attendance_staging_update_office ON public.attendance_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.attendance_register ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.attendance_register FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.attendance_register TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.attendance_register TO service_role;

CREATE POLICY attendance_register_select_member ON public.attendance_register AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY attendance_register_insert_ledger_writer ON public.attendance_register AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY attendance_register_update_ledger_writer ON public.attendance_register AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.machinery_log_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.machinery_log_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.machinery_log_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.machinery_log_staging TO service_role;

CREATE POLICY machinery_log_staging_select_member ON public.machinery_log_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY machinery_log_staging_insert_own_pending ON public.machinery_log_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY machinery_log_staging_update_office ON public.machinery_log_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.machinery_logs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.machinery_logs FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.machinery_logs TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.machinery_logs TO service_role;

CREATE POLICY machinery_logs_select_member ON public.machinery_logs AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY machinery_logs_insert_ledger_writer ON public.machinery_logs AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY machinery_logs_update_ledger_writer ON public.machinery_logs AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0008' WHERE alembic_version.version_num = '0007';

COMMIT;

BEGIN;

-- Running upgrade 0008 -> 0009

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
      entry_confirmation_status VARCHAR(10) NOT NULL DEFAULT 'PENDING' CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, wbs_code) REFERENCES public.wbs_activities (project_id, wbs_code)
    );

CREATE INDEX ix_site_indent_staging_project ON public.site_indent_staging (project_id, entry_confirmation_status);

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
    );

CREATE INDEX ix_site_indents_material ON public.site_indents (project_id, material_code);

CREATE TABLE public.hindrance_staging (
      staging_id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      submitted_by_user_id        UUID NOT NULL REFERENCES public.user_roles(user_id),
      section_name                VARCHAR(120) NOT NULL,
      section_id                  VARCHAR(40) NULL,
      wbs_code                    VARCHAR(40) NULL,
      hindrance_or_variation_type VARCHAR(20) NOT NULL CHECK (hindrance_or_variation_type IN ('rain', 'drawing_delay', 'client_extra', 'material_shortage')),
      responsibility_party        VARCHAR(10) NOT NULL CHECK (responsibility_party IN ('CLIENT', 'WEATHER', 'CONTRACTOR', 'VENDOR')),
      start_time                  TIMESTAMPTZ NOT NULL,
      end_time                    TIMESTAMPTZ NOT NULL,
      downtime_hours              NUMERIC(7,2) NOT NULL CHECK (downtime_hours >= 0),
      variation_executed_qty      NUMERIC(15,3) NULL CHECK (variation_executed_qty > 0),
      unit                        VARCHAR(20) NULL,
      supporting_instruction_ref  VARCHAR(120) NULL,
      description_text            TEXT NOT NULL,
      photo_proof                 TEXT NULL,
      gps_coords                  VARCHAR(40) NULL CHECK (gps_coords ~ '^-?[0-9]{1,2}([.][0-9]+)?,[ ]?-?[0-9]{1,3}([.][0-9]+)?$'),
      weather_log                 TEXT NULL,
      "timestamp"                 TIMESTAMPTZ NOT NULL,
      entry_confirmation_status   VARCHAR(10) NOT NULL DEFAULT 'PENDING' CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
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
    );

CREATE INDEX ix_hindrance_staging_project ON public.hindrance_staging (project_id, entry_confirmation_status);

CREATE TABLE public.hindrance_log (
      hindrance_id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      staging_id                  UUID NOT NULL UNIQUE,
      section_id                  VARCHAR(40) NOT NULL,
      wbs_code                    VARCHAR(40) NULL,
      hindrance_or_variation_type VARCHAR(20) NOT NULL CHECK (hindrance_or_variation_type IN ('rain', 'drawing_delay', 'client_extra', 'material_shortage')),
      responsibility_party        VARCHAR(10) NOT NULL CHECK (responsibility_party IN ('CLIENT', 'WEATHER', 'CONTRACTOR', 'VENDOR')),
      start_time                  TIMESTAMPTZ NOT NULL,
      end_time                    TIMESTAMPTZ NOT NULL,
      downtime_hours              NUMERIC(7,2) NOT NULL CHECK (downtime_hours >= 0),
      variation_executed_qty      NUMERIC(15,3) NULL CHECK (variation_executed_qty > 0),
      unit                        VARCHAR(20) NULL,
      supporting_instruction_ref  VARCHAR(120) NULL,
      description_text            TEXT NOT NULL,
      photo_proof                 TEXT NULL,
      gps_coords                  VARCHAR(40) NULL CHECK (gps_coords ~ '^-?[0-9]{1,2}([.][0-9]+)?,[ ]?-?[0-9]{1,3}([.][0-9]+)?$'),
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
    );

CREATE INDEX ix_hindrance_log_project ON public.hindrance_log (project_id, start_time);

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
    );

ALTER TABLE public.site_indent_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.site_indent_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.site_indent_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.site_indent_staging TO service_role;

CREATE POLICY site_indent_staging_select_member ON public.site_indent_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY site_indent_staging_insert_own_pending ON public.site_indent_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY site_indent_staging_update_office ON public.site_indent_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.site_indents ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.site_indents FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.site_indents TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.site_indents TO service_role;

CREATE POLICY site_indents_select_member ON public.site_indents AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY site_indents_insert_ledger_writer ON public.site_indents AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY site_indents_update_ledger_writer ON public.site_indents AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.hindrance_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.hindrance_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.hindrance_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.hindrance_staging TO service_role;

CREATE POLICY hindrance_staging_select_member ON public.hindrance_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY hindrance_staging_insert_own_pending ON public.hindrance_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY hindrance_staging_update_office ON public.hindrance_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.hindrance_log ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.hindrance_log FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.hindrance_log TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.hindrance_log TO service_role;

CREATE POLICY hindrance_log_select_member ON public.hindrance_log AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY hindrance_log_insert_ledger_writer ON public.hindrance_log AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY hindrance_log_update_ledger_writer ON public.hindrance_log AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.variation_orders ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.variation_orders FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.variation_orders TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.variation_orders TO service_role;

CREATE POLICY variation_orders_select_member ON public.variation_orders AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY variation_orders_insert_unsigned_writer ON public.variation_orders AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id) AND variation_order_signed_rate IS NULL AND signed_by_user_id IS NULL);

CREATE POLICY variation_orders_update_director ON public.variation_orders AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0009' WHERE alembic_version.version_num = '0008';

COMMIT;

BEGIN;

-- Running upgrade 0009 -> 0010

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
    );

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
    );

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
    );

CREATE INDEX ix_cube_test_reminders_due ON public.cube_test_reminders (reminder_status, due_date);

INSERT INTO public.pour_batches
      (pour_batch_id, project_id, staging_id, section_id, boq_item_code, pour_date, submitted_by_user_id)
    SELECT DISTINCT ON (e.pour_batch_id)
           e.pour_batch_id, e.project_id, e.staging_id, e.section_id, e.boq_item_code,
           (e."timestamp" AT TIME ZONE 'Asia/Kolkata')::date, s.submitted_by_user_id
    FROM public.emb_entries e
    JOIN public.work_done_staging s ON s.project_id = e.project_id AND s.staging_id = e.staging_id
    WHERE e.pour_batch_id IS NOT NULL
    ORDER BY e.pour_batch_id, e."timestamp"
    ON CONFLICT DO NOTHING;

ALTER TABLE public.emb_entries
      ADD CONSTRAINT fk_emb_entries_pour_batch
      FOREIGN KEY (project_id, pour_batch_id) REFERENCES public.pour_batches (project_id, pour_batch_id);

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
      entry_confirmation_status   VARCHAR(10) NOT NULL DEFAULT 'PENDING' CHECK (entry_confirmation_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
      created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, staging_id),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code),
      FOREIGN KEY (project_id, pour_batch_id) REFERENCES public.pour_batches (project_id, pour_batch_id),
      CONSTRAINT qa_qc_staging_strength_has_age CHECK (
        compressive_strength_mpa IS NULL OR cube_test_age_days IS NOT NULL),
      CONSTRAINT qa_qc_staging_has_content CHECK (
        slump_mm IS NOT NULL OR compressive_strength_mpa IS NOT NULL OR itp_checklist_responses IS NOT NULL)
    );

CREATE INDEX ix_qa_qc_staging_project ON public.qa_qc_staging (project_id, entry_confirmation_status);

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
    );

CREATE UNIQUE INDEX uq_qa_qc_checks_ncr ON public.qa_qc_checks (project_id, ncr_id) WHERE ncr_id IS NOT NULL;

CREATE INDEX ix_qa_qc_checks_pour ON public.qa_qc_checks (project_id, pour_batch_id);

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
$fn$;

REVOKE ALL ON FUNCTION private.require_director_ncr_closure() FROM PUBLIC;

CREATE TRIGGER trg_qa_qc_checks_ncr_director BEFORE INSERT OR UPDATE ON public.qa_qc_checks FOR EACH ROW EXECUTE FUNCTION private.require_director_ncr_closure();

ALTER TABLE public.itp_quality_baselines ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.itp_quality_baselines FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.itp_quality_baselines TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.itp_quality_baselines TO service_role;

CREATE POLICY itp_quality_baselines_select_member ON public.itp_quality_baselines AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY itp_quality_baselines_insert_master_editor ON public.itp_quality_baselines AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY itp_quality_baselines_update_master_editor ON public.itp_quality_baselines AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.pour_batches ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.pour_batches FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.pour_batches TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.pour_batches TO service_role;

CREATE POLICY pour_batches_select_member ON public.pour_batches AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY pour_batches_insert_ledger_writer ON public.pour_batches AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY pour_batches_update_ledger_writer ON public.pour_batches AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.cube_test_reminders ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.cube_test_reminders FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.cube_test_reminders TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.cube_test_reminders TO service_role;

CREATE POLICY cube_test_reminders_select_member ON public.cube_test_reminders AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY cube_test_reminders_insert_ledger_writer ON public.cube_test_reminders AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY cube_test_reminders_update_ledger_writer ON public.cube_test_reminders AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.qa_qc_staging ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.qa_qc_staging FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.qa_qc_staging TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.qa_qc_staging TO service_role;

CREATE POLICY qa_qc_staging_select_member ON public.qa_qc_staging AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY qa_qc_staging_insert_own_pending ON public.qa_qc_staging AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK (private.is_project_member(project_id) AND submitted_by_user_id = (SELECT auth.uid()) AND entry_confirmation_status = 'PENDING');

CREATE POLICY qa_qc_staging_update_office ON public.qa_qc_staging AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.qa_qc_checks ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.qa_qc_checks FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.qa_qc_checks TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.qa_qc_checks TO service_role;

CREATE POLICY qa_qc_checks_select_member ON public.qa_qc_checks AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY qa_qc_checks_insert_unsigned_writer ON public.qa_qc_checks AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id) AND ncr_closure_signoff = false AND ncr_closed_by_user_id IS NULL);

CREATE POLICY qa_qc_checks_update_director ON public.qa_qc_checks AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0010' WHERE alembic_version.version_num = '0009';

COMMIT;

BEGIN;

-- Running upgrade 0010 -> 0011

CREATE TABLE public.vendor_invoices (
      vendor_invoice_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id               VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      vendor_id                VARCHAR(40) NOT NULL REFERENCES public.vendors(vendor_id),
      vendor_invoice_no        VARCHAR(60) NOT NULL,
      invoice_category         VARCHAR(16) NOT NULL
                               CHECK (invoice_category IN ('MATERIAL', 'RENTAL', 'SUBCONTRACTOR', 'SERVICE')),
      po_number                VARCHAR(40) NULL,
      challan_no               VARCHAR(60) NULL,
      asset_id                 VARCHAR(40) NULL REFERENCES public.machinery_assets(asset_id),
      subcontractor_id         VARCHAR(40) NULL,
      material_code            VARCHAR(40) NULL,
      invoice_date             DATE NOT NULL,
      invoice_qty              NUMERIC(15,3) NULL CHECK (invoice_qty >= 0),
      invoice_amount           NUMERIC(15,2) NOT NULL CHECK (invoice_amount >= 0),
      gst_amount               NUMERIC(15,2) NOT NULL CHECK (gst_amount >= 0),
      vendor_quote_rates       NUMERIC(15,2) NULL CHECK (vendor_quote_rates >= 0),
      gst_180_day_itc_due_date DATE NOT NULL,
      three_way_match_status   VARCHAR(14) NULL
                               CHECK (three_way_match_status IN ('MATCHED', 'QTY_MISMATCH', 'RATE_MISMATCH')),
      match_detail             JSONB NULL,
      invoice_approval_status  VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                               CHECK (invoice_approval_status IN ('PENDING', 'APPROVED', 'REJECTED')),
      approved_by_user_id      UUID NULL REFERENCES public.user_roles(user_id),
      approved_at              TIMESTAMPTZ NULL,
      resolution_note          TEXT NULL,
      recorded_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (vendor_id, vendor_invoice_no),
      FOREIGN KEY (project_id, po_number) REFERENCES public.purchase_orders (project_id, po_number),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT vendor_invoices_material_refs CHECK (
        invoice_category <> 'MATERIAL'
        OR (po_number IS NOT NULL AND challan_no IS NOT NULL AND material_code IS NOT NULL
            AND invoice_qty IS NOT NULL AND vendor_quote_rates IS NOT NULL)),
      CONSTRAINT vendor_invoices_rental_refs CHECK (
        invoice_category <> 'RENTAL'
        OR (asset_id IS NOT NULL AND invoice_qty IS NOT NULL AND vendor_quote_rates IS NOT NULL)),
      CONSTRAINT vendor_invoices_subcontractor_refs CHECK (
        invoice_category <> 'SUBCONTRACTOR' OR subcontractor_id IS NOT NULL),
      CONSTRAINT vendor_invoices_match_only_when_applicable CHECK (
        (invoice_category IN ('MATERIAL', 'RENTAL')) = (three_way_match_status IS NOT NULL)),
      CONSTRAINT vendor_invoices_approval_complete CHECK (
        invoice_approval_status <> 'APPROVED' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)),
      CONSTRAINT vendor_invoices_mismatch_needs_note CHECK (
        invoice_approval_status <> 'APPROVED'
        OR three_way_match_status IS NULL OR three_way_match_status = 'MATCHED'
        OR resolution_note IS NOT NULL)
    );

CREATE INDEX ix_vendor_invoices_project ON public.vendor_invoices (project_id, invoice_approval_status);

CREATE TABLE public.bank_instruments (
      bg_or_emd_id          VARCHAR(40) PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      project_id            VARCHAR(40) NULL REFERENCES public.projects(project_id),
      instrument_type       VARCHAR(3) NOT NULL CHECK (instrument_type IN ('BG', 'EMD', 'FSD')),
      amount                NUMERIC(15,2) NOT NULL CHECK (amount > 0),
      issue_date            DATE NOT NULL,
      expiry_date           DATE NOT NULL,
      status                VARCHAR(8) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'RELEASED')),
      bg_release_date       DATE NULL,
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT bank_instruments_dates CHECK (expiry_date >= issue_date),
      CONSTRAINT bank_instruments_release_matches_status CHECK ((status = 'RELEASED') = (bg_release_date IS NOT NULL))
    );

CREATE TABLE public.subcontractor_advances (
      advance_id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                 VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id           VARCHAR(40) NOT NULL,
      transaction_date           DATE NOT NULL,
      subcontractor_advance_paid NUMERIC(15,2) NOT NULL CHECK (subcontractor_advance_paid > 0),
      reference_doc_no           VARCHAR(60) NOT NULL,
      created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id)
    );

CREATE TABLE public.site_petty_cash_expenses (
      expense_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id              VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      transaction_date        DATE NOT NULL,
      site_petty_cash_expense NUMERIC(15,2) NOT NULL CHECK (site_petty_cash_expense > 0),
      section_id              VARCHAR(40) NULL,
      description             TEXT NOT NULL,
      reference_doc_no        VARCHAR(60) NULL,
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id)
    );

CREATE TABLE public.treasury_transactions (
      transaction_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      transaction_date          DATE NOT NULL,
      reference_doc_no          VARCHAR(60) NOT NULL,
      bank_receipt_amount       NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (bank_receipt_amount >= 0),
      bank_payment_amount       NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (bank_payment_amount >= 0),
      cc_od_drawn_amount        NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (cc_od_drawn_amount >= 0),
      client_advance_received   NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (client_advance_received >= 0),
      retention_released_amount NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (retention_released_amount >= 0),
      retention_release_date    DATE NULL,
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT treasury_retention_has_date CHECK (
        retention_released_amount = 0 OR retention_release_date IS NOT NULL),
      CONSTRAINT treasury_has_amount CHECK (
        bank_receipt_amount > 0 OR bank_payment_amount > 0 OR cc_od_drawn_amount > 0
        OR client_advance_received > 0 OR retention_released_amount > 0)
    );

CREATE INDEX ix_treasury_transactions_date ON public.treasury_transactions (project_id, transaction_date);

CREATE TABLE public.ra_bills (
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      ra_bill_no                  VARCHAR(40) NOT NULL,
      client_category             VARCHAR(20) NOT NULL CHECK (client_category IN ('GOVT_PSU', 'PRIVATE_COMMERCIAL')),
      as_of                       DATE NOT NULL,
      current_bill_gross_amount   NUMERIC(15,2) NOT NULL,
      cumulative_billed_amount    NUMERIC(15,2) NOT NULL,
      retention_deduction         NUMERIC(15,2) NOT NULL,
      advance_adjustment          NUMERIC(15,2) NOT NULL CHECK (advance_adjustment >= 0),
      it_tds_deduction            NUMERIC(15,2) NOT NULL,
      gst_tds_deduction           NUMERIC(15,2) NOT NULL,
      bocw_cess_deduction         NUMERIC(15,2) NOT NULL,
      gst_payable                 NUMERIC(15,2) NOT NULL,
      net_receivable_amount       NUMERIC(15,2) NOT NULL,
      advance_balance_after       NUMERIC(15,2) NOT NULL CHECK (advance_balance_after >= 0),
      ra_bill_submission_date     DATE NULL,
      client_certification_date   DATE NULL,
      ra_bill_approval_status     VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
                                  CHECK (ra_bill_approval_status IN
                                         ('DRAFT', 'DIRECTOR_APPROVED', 'SUBMITTED', 'CERTIFIED')),
      approved_by_user_id         UUID NULL REFERENCES public.user_roles(user_id),
      approved_at                 TIMESTAMPTZ NULL,
      created_by_user_id          UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, ra_bill_no),
      CONSTRAINT ra_bills_approved_complete CHECK (
        ra_bill_approval_status = 'DRAFT' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)),
      CONSTRAINT ra_bills_submitted_has_date CHECK (
        ra_bill_approval_status NOT IN ('SUBMITTED', 'CERTIFIED') OR ra_bill_submission_date IS NOT NULL),
      CONSTRAINT ra_bills_certified_has_date CHECK (
        ra_bill_approval_status <> 'CERTIFIED' OR client_certification_date IS NOT NULL)
    );

CREATE TABLE public.ra_bill_lines (
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      ra_bill_no           VARCHAR(40) NOT NULL,
      boq_item_code        VARCHAR(40) NOT NULL,
      qty                  NUMERIC(15,3) NOT NULL,
      unit_rate            NUMERIC(15,2) NOT NULL CHECK (unit_rate >= 0),
      amount               NUMERIC(15,2) NOT NULL,
      gst_slab             NUMERIC(6,3) NOT NULL CHECK (gst_slab IN (0, 5, 12, 18, 28, 40)),
      retention_pct        NUMERIC(6,3) NOT NULL CHECK (retention_pct BETWEEN 0 AND 100),
      client_certified_qty NUMERIC(15,3) NULL CHECK (client_certified_qty >= 0),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, ra_bill_no, boq_item_code),
      FOREIGN KEY (project_id, ra_bill_no) REFERENCES public.ra_bills (project_id, ra_bill_no),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code)
    );

CREATE TABLE public.subcontractor_settlements (
      settlement_id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id                       VARCHAR(40) NOT NULL,
      period_start                           DATE NOT NULL,
      period_end                             DATE NOT NULL,
      verified_work_qty                      NUMERIC(15,3) NOT NULL,
      gross_payable                          NUMERIC(15,2) NOT NULL,
      advance_deducted                       NUMERIC(15,2) NOT NULL CHECK (advance_deducted >= 0),
      net_payable                            NUMERIC(15,2) NOT NULL,
      muster_vs_allocated_headcount_variance INTEGER NOT NULL,
      created_by_user_id                     UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at                             TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, settlement_id),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT subcontractor_settlements_period CHECK (period_end >= period_start),
      CONSTRAINT subcontractor_settlements_net CHECK (net_payable = gross_payable - advance_deducted)
    );

CREATE TABLE public.subcontractor_settlement_lines (
      project_id        VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      settlement_id     UUID NOT NULL,
      subcontractor_id  VARCHAR(40) NOT NULL,
      boq_item_code     VARCHAR(40) NOT NULL,
      verified_work_qty NUMERIC(15,3) NOT NULL,
      piece_rate        NUMERIC(15,2) NOT NULL CHECK (piece_rate >= 0),
      line_amount       NUMERIC(15,2) NOT NULL,
      created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, settlement_id, boq_item_code),
      FOREIGN KEY (project_id, settlement_id)
        REFERENCES public.subcontractor_settlements (project_id, settlement_id),
      FOREIGN KEY (project_id, subcontractor_id, boq_item_code)
        REFERENCES public.subcontractor_work_rates (project_id, subcontractor_id, boq_item_code)
    );

CREATE OR REPLACE FUNCTION private.require_director_ra_bill_approval()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  IF NEW.ra_bill_approval_status <> 'DRAFT'
     AND (TG_OP = 'INSERT' OR OLD.ra_bill_approval_status = 'DRAFT') THEN
    IF NOT EXISTS (
      SELECT 1 FROM public.user_roles u
      WHERE u.user_id = NEW.approved_by_user_id AND u.role = 'DIRECTOR' AND u.is_active
    ) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'an RA bill leaves DRAFT only with an active DIRECTOR as approved_by_user_id';
    END IF;
    IF (SELECT auth.uid()) IS NOT NULL AND NEW.approved_by_user_id <> (SELECT auth.uid()) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'approved_by_user_id must be the signing user';
    END IF;
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.ra_bill_approval_status <> 'DRAFT' AND NEW.ra_bill_approval_status = 'DRAFT' THEN
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
      MESSAGE = 'an approved RA bill cannot return to DRAFT';
  END IF;
  RETURN NEW;
END
$fn$;

REVOKE ALL ON FUNCTION private.require_director_ra_bill_approval() FROM PUBLIC;

CREATE TRIGGER trg_ra_bills_director_approval BEFORE INSERT OR UPDATE ON public.ra_bills FOR EACH ROW EXECUTE FUNCTION private.require_director_ra_bill_approval();

ALTER TABLE public.vendor_invoices ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.vendor_invoices FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.vendor_invoices TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.vendor_invoices TO service_role;

CREATE POLICY vendor_invoices_select_member ON public.vendor_invoices AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY vendor_invoices_insert_ledger_writer ON public.vendor_invoices AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY vendor_invoices_update_ledger_writer ON public.vendor_invoices AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.bank_instruments ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.bank_instruments FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.bank_instruments TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.bank_instruments TO service_role;

CREATE POLICY bank_instruments_select_same_entity ON public.bank_instruments AS PERMISSIVE FOR SELECT TO authenticated USING (entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY bank_instruments_insert_entity_writer ON public.bank_instruments AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

CREATE POLICY bank_instruments_update_entity_writer ON public.bank_instruments AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id())) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND entity_or_division_id = (SELECT private.user_entity_id()));

ALTER TABLE public.subcontractor_advances ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.subcontractor_advances FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.subcontractor_advances TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.subcontractor_advances TO service_role;

CREATE POLICY subcontractor_advances_select_member ON public.subcontractor_advances AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY subcontractor_advances_insert_ledger_writer ON public.subcontractor_advances AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY subcontractor_advances_update_ledger_writer ON public.subcontractor_advances AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.site_petty_cash_expenses ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.site_petty_cash_expenses FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.site_petty_cash_expenses TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.site_petty_cash_expenses TO service_role;

CREATE POLICY site_petty_cash_expenses_select_member ON public.site_petty_cash_expenses AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY site_petty_cash_expenses_insert_ledger_writer ON public.site_petty_cash_expenses AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY site_petty_cash_expenses_update_ledger_writer ON public.site_petty_cash_expenses AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.treasury_transactions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.treasury_transactions FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.treasury_transactions TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.treasury_transactions TO service_role;

CREATE POLICY treasury_transactions_select_member ON public.treasury_transactions AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY treasury_transactions_insert_ledger_writer ON public.treasury_transactions AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY treasury_transactions_update_ledger_writer ON public.treasury_transactions AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.ra_bills ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.ra_bills FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.ra_bills TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.ra_bills TO service_role;

CREATE POLICY ra_bills_select_member ON public.ra_bills AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY ra_bills_insert_ledger_writer ON public.ra_bills AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY ra_bills_update_ledger_writer ON public.ra_bills AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.ra_bill_lines ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.ra_bill_lines FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.ra_bill_lines TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.ra_bill_lines TO service_role;

CREATE POLICY ra_bill_lines_select_member ON public.ra_bill_lines AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY ra_bill_lines_insert_ledger_writer ON public.ra_bill_lines AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY ra_bill_lines_update_ledger_writer ON public.ra_bill_lines AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.subcontractor_settlements ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.subcontractor_settlements FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.subcontractor_settlements TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.subcontractor_settlements TO service_role;

CREATE POLICY subcontractor_settlements_select_member ON public.subcontractor_settlements AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY subcontractor_settlements_insert_ledger_writer ON public.subcontractor_settlements AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY subcontractor_settlements_update_ledger_writer ON public.subcontractor_settlements AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.subcontractor_settlement_lines ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.subcontractor_settlement_lines FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.subcontractor_settlement_lines TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.subcontractor_settlement_lines TO service_role;

CREATE POLICY subcontractor_settlement_lines_select_member ON public.subcontractor_settlement_lines AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY subcontractor_settlement_lines_insert_ledger_writer ON public.subcontractor_settlement_lines AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY subcontractor_settlement_lines_update_ledger_writer ON public.subcontractor_settlement_lines AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0011' WHERE alembic_version.version_num = '0010';

COMMIT;

BEGIN;

-- Running upgrade 0011 -> 0012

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
    );

CREATE TABLE public.survey_cross_sections (
      project_id          VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      chainage_or_section VARCHAR(60) NOT NULL,
      initial_ground_level NUMERIC(10,3) NOT NULL,
      design_level        NUMERIC(10,3) NOT NULL,
      cut_volume_cum      NUMERIC(15,3) NOT NULL CHECK (cut_volume_cum >= 0),
      fill_volume_cum     NUMERIC(15,3) NOT NULL CHECK (fill_volume_cum >= 0),
      created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, chainage_or_section)
    );

ALTER TABLE public.bar_bending_schedules ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.bar_bending_schedules FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.bar_bending_schedules TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.bar_bending_schedules TO service_role;

CREATE POLICY bar_bending_schedules_select_member ON public.bar_bending_schedules AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY bar_bending_schedules_insert_master_editor ON public.bar_bending_schedules AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY bar_bending_schedules_update_master_editor ON public.bar_bending_schedules AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.survey_cross_sections ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.survey_cross_sections FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE ON public.survey_cross_sections TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.survey_cross_sections TO service_role;

CREATE POLICY survey_cross_sections_select_member ON public.survey_cross_sections AS PERMISSIVE FOR SELECT TO authenticated USING (private.is_project_member(project_id));

CREATE POLICY survey_cross_sections_insert_master_editor ON public.survey_cross_sections AS PERMISSIVE FOR INSERT TO authenticated WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE POLICY survey_cross_sections_update_master_editor ON public.survey_cross_sections AS PERMISSIVE FOR UPDATE TO authenticated USING ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id)) WITH CHECK ((SELECT private.has_role(ARRAY['ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

UPDATE alembic_version SET version_num='0012' WHERE alembic_version.version_num = '0011';

COMMIT;

BEGIN;

-- Running upgrade 0012 -> 0013

ALTER TABLE public.purchase_orders
      ADD COLUMN po_approval_status VARCHAR(20) NOT NULL DEFAULT 'PENDING_APPROVAL'
        CONSTRAINT purchase_orders_approval_status_check
        CHECK (po_approval_status IN ('PENDING_APPROVAL', 'APPROVED', 'REJECTED')),
      ADD COLUMN approved_by_user_id UUID NULL REFERENCES public.user_roles(user_id),
      ADD COLUMN approved_at TIMESTAMPTZ NULL,
      ADD COLUMN created_by_user_id UUID NULL REFERENCES public.user_roles(user_id),
      ADD COLUMN source_indent_id UUID NULL REFERENCES public.site_indents(indent_id);

UPDATE public.purchase_orders SET po_approval_status = 'APPROVED', approved_at = created_at;

ALTER TABLE public.purchase_orders ADD CONSTRAINT po_approved_complete CHECK (
      po_approval_status <> 'APPROVED' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)
    ) NOT VALID;

CREATE INDEX ix_purchase_orders_status ON public.purchase_orders (project_id, po_approval_status);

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
$fn$;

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
$fn$;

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
$fn$;

REVOKE ALL ON FUNCTION private.require_po_approval_authority() FROM PUBLIC;

REVOKE ALL ON FUNCTION private.lock_approved_po_lines() FROM PUBLIC;

REVOKE ALL ON FUNCTION private.require_director_vo_signature() FROM PUBLIC;

CREATE TRIGGER trg_purchase_orders_approval BEFORE INSERT OR UPDATE ON public.purchase_orders FOR EACH ROW EXECUTE FUNCTION private.require_po_approval_authority();

CREATE TRIGGER trg_po_lines_lock BEFORE INSERT OR UPDATE ON public.purchase_order_lines FOR EACH ROW EXECUTE FUNCTION private.lock_approved_po_lines();

CREATE TRIGGER trg_variation_orders_director_signature BEFORE INSERT OR UPDATE ON public.variation_orders FOR EACH ROW EXECUTE FUNCTION private.require_director_vo_signature();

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
    );

CREATE UNIQUE INDEX uq_approval_requests_live_subject
        ON public.approval_requests (gate_type, project_id, subject_ref) WHERE status = 'PENDING';

CREATE INDEX ix_approval_requests_inbox ON public.approval_requests (project_id, status, created_at);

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
    );

CREATE INDEX ix_approval_decisions_request ON public.approval_decisions (approval_request_id);

ALTER TABLE public.approval_requests ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.approval_requests FROM PUBLIC, anon, authenticated;

GRANT SELECT ON public.approval_requests TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.approval_requests TO service_role;

CREATE POLICY approval_requests_select_office_member ON public.approval_requests AS PERMISSIVE FOR SELECT TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

ALTER TABLE public.approval_decisions ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.approval_decisions FROM PUBLIC, anon, authenticated;

GRANT SELECT ON public.approval_decisions TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.approval_decisions TO service_role;

CREATE POLICY approval_decisions_select_office_member ON public.approval_decisions AS PERMISSIVE FOR SELECT TO authenticated USING ((SELECT private.has_role(ARRAY['BILLING_ENGINEER', 'ADMIN', 'DIRECTOR']::text[])) AND private.is_project_member(project_id));

CREATE SCHEMA langgraph;

REVOKE ALL ON SCHEMA langgraph FROM PUBLIC, anon, authenticated;

CREATE TABLE langgraph.checkpoint_migrations (v INTEGER PRIMARY KEY);

CREATE TABLE langgraph.checkpoints (
      thread_id TEXT NOT NULL,
      checkpoint_ns TEXT NOT NULL DEFAULT '',
      checkpoint_id TEXT NOT NULL,
      parent_checkpoint_id TEXT,
      type TEXT,
      checkpoint JSONB NOT NULL,
      metadata JSONB NOT NULL DEFAULT '{}',
      PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
    );

CREATE TABLE langgraph.checkpoint_blobs (
      thread_id TEXT NOT NULL,
      checkpoint_ns TEXT NOT NULL DEFAULT '',
      channel TEXT NOT NULL,
      version TEXT NOT NULL,
      type TEXT NOT NULL,
      blob BYTEA,
      PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
    );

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
    );

CREATE INDEX checkpoints_thread_id_idx ON langgraph.checkpoints (thread_id);

CREATE INDEX checkpoint_blobs_thread_id_idx ON langgraph.checkpoint_blobs (thread_id);

CREATE INDEX checkpoint_writes_thread_id_idx ON langgraph.checkpoint_writes (thread_id);

INSERT INTO langgraph.checkpoint_migrations (v) SELECT g FROM generate_series(0, 9) AS g;

ALTER TABLE langgraph.checkpoint_migrations ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON langgraph.checkpoint_migrations FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON langgraph.checkpoint_migrations TO service_role;

ALTER TABLE langgraph.checkpoints ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON langgraph.checkpoints FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON langgraph.checkpoints TO service_role;

ALTER TABLE langgraph.checkpoint_blobs ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON langgraph.checkpoint_blobs FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON langgraph.checkpoint_blobs TO service_role;

ALTER TABLE langgraph.checkpoint_writes ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON langgraph.checkpoint_writes FROM PUBLIC, anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON langgraph.checkpoint_writes TO service_role;

UPDATE alembic_version SET version_num='0013' WHERE alembic_version.version_num = '0012';

COMMIT;

