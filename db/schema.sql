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

