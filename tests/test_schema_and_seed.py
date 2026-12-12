"""Slice 1 verification: schema shape, security locks, seed integrity, models.

All money/quantity assertions use exact Decimal equality (no tolerances).
"""
import json
from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import psycopg
import pytest
from psycopg import errors, sql
from pydantic import ValidationError

from app.engine.measurement import compute_line_qty
from app.engine.units import normalize_to_base_unit
from app.models import ALL_MODELS, MasterBoqItem, Project
from conftest import act_as, act_as_owner
from scripts.generate_fake_project import SBX1, SBX2, USER_IDS, build_all, uid

D = Decimal
ROOT = Path(__file__).resolve().parents[1]

EXPECTED_TABLES = {
    "entity_credit_limits", "rate_analysis_recipes", "projects", "user_roles", "user_project_assignments",
    "master_boq", "custom_sections", "section_boq_allocations", "wbs_activities", "wbs_dependencies",
    "materials", "material_unit_conversions", "material_consumption_norms", "vendors", "purchase_orders",
    "purchase_order_lines", "subcontractors", "project_subcontractors", "subcontractor_work_rates",
    "cutover_project_baseline", "cutover_section_boq_baseline", "cutover_material_baseline",
    "cutover_subcontractor_baseline", "work_done_staging", "emb_entries", "material_inward_staging",
    "material_receipts", "material_issue_staging", "material_issues",
    "whatsapp_webhook_events",
    # Slice 4A
    "trade_wage_rates", "machinery_assets", "attendance_staging", "attendance_register",
    "machinery_log_staging", "machinery_logs", "site_indent_staging", "site_indents",
    "hindrance_staging", "hindrance_log", "variation_orders", "itp_quality_baselines", "pour_batches",
    "cube_test_reminders", "qa_qc_staging", "qa_qc_checks", "vendor_invoices", "bank_instruments",
    "subcontractor_advances", "site_petty_cash_expenses", "treasury_transactions", "ra_bills",
    "ra_bill_lines", "subcontractor_settlements", "subcontractor_settlement_lines",
    "bar_bending_schedules", "survey_cross_sections",
    # Slice 4B
    "approval_requests", "approval_decisions",
}
# machinery_assets / bank_instruments are entity-level registers (bank_instruments.project_id is optional)
ENTITY_SCOPED = {"entity_credit_limits", "rate_analysis_recipes", "user_roles", "vendors", "subcontractors",
                 "machinery_assets", "bank_instruments"}
SYSTEM_SCOPED = {"whatsapp_webhook_events"}  # webhook log: project unknown until the sender is resolved
PROJECT_SCOPED = EXPECTED_TABLES - ENTITY_SCOPED - SYSTEM_SCOPED - {"projects"}
MONEY_COLUMNS = {
    "sanctioned_bg_limit", "sanctioned_cc_od_limit", "active_tender_bid_value", "contract_value",
    "budget_at_completion", "approval_limit_inr", "unit_rate", "unit_purchase_price", "ordering_cost_per_po",
    "holding_cost_per_unit_period", "po_unit_rate", "piece_rate", "opening_billed_amount",
    "opening_actual_cost_spent", "opening_locked_retention", "opening_client_advance_balance",
    "opening_subcontractor_advance", "fuel_rate_per_liter", "planned_value_curve",
    # Slice 4A
    "standard_daily_wage_rate", "rental_rate", "owned_asset_daily_cost", "invoice_amount", "gst_amount",
    "vendor_quote_rates", "subcontractor_advance_paid", "site_petty_cash_expense", "bank_receipt_amount",
    "bank_payment_amount", "cc_od_drawn_amount", "client_advance_received", "retention_released_amount",
    "variation_order_signed_rate", "gross_payable", "advance_deducted", "net_payable",
    "current_bill_gross_amount", "cumulative_billed_amount", "retention_deduction", "advance_adjustment",
    "it_tds_deduction", "gst_tds_deduction", "bocw_cess_deduction", "gst_payable", "net_receivable_amount",
    "advance_balance_after", "line_amount", "amount", "fuel_liters_per_hour", "fuel_km_per_liter",
}
QTY_COLUMNS = {
    "contracted_qty", "section_allocated_qty_ceiling", "opening_executed_qty", "opening_stock_qty",
    "computed_qty", "cumulative_qty", "qty_received", "weighbridge_net_weight", "received_qty_base_unit",
    "qty_issued_or_consumed", "issued_qty_base_unit", "po_qty", "total_project_estimated_qty",
    "count_or_raw_qty", "min_order_qty_moq", "site_storage_capacity_limit",
    # Slice 4A
    "standard_fuel_liters_per_hour", "standard_km_per_liter", "diesel_issued_liters", "qty_needed",
    "qty_needed_base_unit", "variation_executed_qty", "executed_qty", "invoice_qty", "verified_work_qty", "qty",
    "client_certified_qty", "cut_volume_cum", "fill_volume_cum", "theoretical_steel_weight_kg",
}


def q2(x):
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def q3(x):
    return x.quantize(D("0.001"), rounding=ROUND_HALF_UP)


def fetch(conn, query, params=None):
    return conn.execute(query, params).fetchall()


def insert(conn, table, row):
    cols = list(row)
    stmt = sql.SQL("INSERT INTO public.{} ({}) VALUES ({})").format(
        sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, cols)),
        sql.SQL(", ").join(sql.Placeholder() * len(cols)))
    conn.execute(stmt, [row[c] for c in cols])


NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def pending_work_done_row(user_key="SE-01", **overrides):
    row = dict(project_id=SBX1, submitted_by_user_id=USER_IDS[user_key], section_name="blk a fdn",
               boq_item_code="EW-EXC-01", count_or_raw_qty=D("10.000"), timestamp=NOW)
    row.update(overrides)
    return row


def emb_row_from_wd12(**overrides):
    row = dict(project_id=SBX1, staging_id=uid(f"wds:{SBX1}:wd12"), section_id="SEC-A-FDN",
               boq_item_code="EW-BKF-01", entry_type="ADD", length_m=D("24.000"), breadth_m=D("12.000"),
               depth_or_height_m=D("0.600"), unit="CUM", computed_qty=D("172.800"),
               cumulative_qty=D("172.800"), timestamp=NOW)
    row.update(overrides)
    return row


# =========================================================================
# Structure
# =========================================================================
class TestStructure:
    def test_all_canonical_tables_exist(self, conn):
        tables = {r[0] for r in fetch(conn, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        assert EXPECTED_TABLES <= tables
        assert tables - EXPECTED_TABLES == {"alembic_version"}

    @pytest.mark.parametrize("table", sorted(PROJECT_SCOPED))
    def test_project_id_is_mandatory_fk(self, conn, table):
        nullable = fetch(conn, """SELECT is_nullable FROM information_schema.columns
                                  WHERE table_schema = 'public' AND table_name = %s AND column_name = 'project_id'""",
                         (table,))
        assert nullable == [("NO",)], f"{table}.project_id must exist and be NOT NULL"
        has_fk = fetch(conn, """
            SELECT EXISTS (
              SELECT 1 FROM pg_constraint c
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
              WHERE c.contype = 'f' AND c.conrelid = ('public.' || %s)::regclass
                AND c.confrelid = 'public.projects'::regclass
                AND array_length(c.conkey, 1) = 1 AND a.attname = 'project_id')""", (table,))
        assert has_fk == [(True,)], f"{table}.project_id must reference projects(project_id)"

    @pytest.mark.parametrize("table", ["emb_entries", "work_done_staging"])
    def test_pour_batch_id_hook(self, conn, table):
        col = fetch(conn, """SELECT data_type, is_nullable FROM information_schema.columns
                             WHERE table_schema = 'public' AND table_name = %s AND column_name = 'pour_batch_id'""",
                    (table,))
        assert col == [("uuid", "YES")]

    def test_billing_hold_status_hook(self, conn):
        col = fetch(conn, """SELECT data_type, is_nullable, column_default FROM information_schema.columns
                             WHERE table_schema = 'public' AND table_name = 'emb_entries'
                               AND column_name = 'billing_hold_status'""")
        assert col and col[0][0] == "character varying" and col[0][1] == "NO"
        assert col[0][2].startswith("'READY'")
        (defn,) = fetch(conn, """SELECT pg_get_constraintdef(oid) FROM pg_constraint
                                 WHERE conname = 'emb_entries_billing_hold_status_check'""")[0]
        assert "'READY'" in defn and "'HOLD_BILLING'" in defn

    @pytest.mark.parametrize("table", ["master_boq", "material_consumption_norms"])
    def test_rate_analysis_recipe_hook(self, conn, table):
        col = fetch(conn, """SELECT data_type, is_nullable FROM information_schema.columns
                             WHERE table_schema = 'public' AND table_name = %s
                               AND column_name = 'rate_analysis_recipe_id'""", (table,))
        assert col == [("uuid", "YES")]
        fk = fetch(conn, """SELECT count(*) FROM pg_constraint
                            WHERE contype = 'f' AND conrelid = ('public.' || %s)::regclass
                              AND confrelid = 'public.rate_analysis_recipes'::regclass""", (table,))
        assert fk == [(1,)]

    @pytest.mark.parametrize("table, pk, fields", [
        ("cutover_project_baseline", ["project_id"],
         {"cutover_date", "opening_billed_amount", "opening_actual_cost_spent", "opening_locked_retention",
          "opening_client_advance_balance"}),
        ("cutover_section_boq_baseline", ["project_id", "section_id", "boq_item_code"], {"opening_executed_qty"}),
        ("cutover_material_baseline", ["project_id", "material_code"], {"opening_stock_qty"}),
        ("cutover_subcontractor_baseline", ["project_id", "subcontractor_id"], {"opening_subcontractor_advance"}),
    ])
    def test_cutover_split_by_granularity(self, conn, table, pk, fields):
        got_pk = [r[0] for r in fetch(conn, """
            SELECT a.attname FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY (i.indkey)
            WHERE i.indrelid = ('public.' || %s)::regclass AND i.indisprimary
            ORDER BY array_position(i.indkey::int2[], a.attnum)""", (table,))]
        assert got_pk == pk
        cols = {r[0] for r in fetch(conn, """SELECT column_name FROM information_schema.columns
                                             WHERE table_schema = 'public' AND table_name = %s""", (table,))}
        assert cols == set(pk) | fields | {"created_at"}

    def test_no_binary_float_columns(self, conn):
        bad = fetch(conn, """SELECT table_name, column_name, data_type FROM information_schema.columns
                             WHERE table_schema = 'public' AND data_type IN ('real', 'double precision', 'money')""")
        assert bad == []

    def test_money_and_quantity_precision(self, conn):
        cols = fetch(conn, """SELECT table_name, column_name, data_type, numeric_precision, numeric_scale
                              FROM information_schema.columns
                              WHERE table_schema = 'public' AND column_name = ANY(%s)""",
                     (sorted(MONEY_COLUMNS | QTY_COLUMNS),))
        seen = set()
        for table, col, dtype, prec, scale in cols:
            seen.add(col)
            want = (15, 2) if col in MONEY_COLUMNS else (15, 3)
            assert dtype == "numeric" and (prec, scale) == want, f"{table}.{col} is {dtype}({prec},{scale})"
        assert seen == MONEY_COLUMNS | QTY_COLUMNS

    def test_challan_uniqueness_scope(self, conn):
        (defn,) = fetch(conn, """SELECT pg_get_constraintdef(oid) FROM pg_constraint
                                 WHERE conname = 'uq_material_receipts_challan'""")[0]
        assert defn == "UNIQUE (project_id, vendor_id, challan_no)"
        (idx,) = fetch(conn, """SELECT indexdef FROM pg_indexes
                                WHERE indexname = 'uq_material_inward_staging_live_challan'""")[0]
        assert "UNIQUE" in idx and "(project_id, vendor_id, challan_no)" in idx and "REJECTED" in idx


# =========================================================================
# Security locks (static)
# =========================================================================
class TestSecurityLocks:
    def test_rls_enabled_on_every_table(self, conn):
        rows = fetch(conn, """SELECT c.relname, c.relrowsecurity FROM pg_class c
                              WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')""")
        assert len(rows) == len(EXPECTED_TABLES) + 1
        assert [name for name, rls in rows if not rls] == []

    def test_no_permissive_true_policies(self, conn):
        rows = fetch(conn, "SELECT tablename, policyname, qual, with_check FROM pg_policies WHERE schemaname = 'public'")
        assert rows, "expected policies"

        def is_true(expr):
            return expr is not None and expr.replace("(", "").replace(")", "").strip().lower() == "true"

        assert [(t, p) for t, p, q, w in rows if is_true(q) or is_true(w)] == []

    def test_policies_target_only_authenticated(self, conn):
        rows = fetch(conn, "SELECT policyname, roles::text[] FROM pg_policies WHERE schemaname = 'public'")
        assert [(p, r) for p, r in rows if r != ["authenticated"]] == []

    def test_every_table_has_policies(self, conn):
        with_policies = {r[0] for r in fetch(conn, "SELECT DISTINCT tablename FROM pg_policies WHERE schemaname = 'public'")}
        assert EXPECTED_TABLES - with_policies == set()

    def test_anon_and_public_have_no_table_privileges(self, conn):
        rows = fetch(conn, """
            SELECT c.relname, a.privilege_type, a.grantee FROM pg_class c
            CROSS JOIN LATERAL aclexplode(c.relacl) a
            WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
              AND (a.grantee = 0 OR a.grantee = 'anon'::regrole)""")
        assert rows == []

    @pytest.mark.parametrize("table", ["emb_entries", "material_receipts", "material_issues",
                                       "cutover_project_baseline", "master_boq"])
    def test_authenticated_cannot_delete_locked_tables(self, conn, table):
        assert fetch(conn, "SELECT has_table_privilege('authenticated', %s, 'DELETE')", (f"public.{table}",)) == [(False,)]


# =========================================================================
# RLS behaviour (impersonating seeded users)
# =========================================================================
class TestRlsBehaviour:
    def test_site_engineer_can_insert_own_pending_staging(self, conn):
        act_as(conn, "SE-01")
        insert(conn, "work_done_staging", pending_work_done_row())

    def test_site_engineer_cannot_insert_confirmed_staging(self, conn):
        act_as(conn, "SE-01")
        with pytest.raises(errors.InsufficientPrivilege):
            insert(conn, "work_done_staging", pending_work_done_row(entry_confirmation_status="CONFIRMED"))

    def test_site_engineer_cannot_spoof_submitter(self, conn):
        act_as(conn, "SE-01")
        with pytest.raises(errors.InsufficientPrivilege):
            insert(conn, "work_done_staging", pending_work_done_row(submitted_by_user_id=USER_IDS["SE-02"]))

    def test_storekeeper_cannot_insert_into_other_project(self, conn):
        act_as(conn, "SK-01")
        with pytest.raises(errors.InsufficientPrivilege):
            insert(conn, "material_issue_staging", dict(
                project_id=SBX2, submitted_by_user_id=USER_IDS["SK-01"], material_code="M-OPC53",
                section_name="hall gf", qty_issued_or_consumed=D("5"), unit="BAGS", timestamp=NOW))

    @pytest.mark.parametrize("user_key", ["SE-01", "SK-01", "SUP-01", "OP-01"])
    def test_field_roles_cannot_insert_emb_ledger(self, conn, user_key):
        act_as(conn, user_key)
        with pytest.raises(errors.InsufficientPrivilege):
            insert(conn, "emb_entries", emb_row_from_wd12())

    def test_storekeeper_cannot_insert_receipt_or_issue_ledgers(self, conn):
        act_as(conn, "SK-01")
        with pytest.raises(errors.InsufficientPrivilege):
            with conn.transaction():
                insert(conn, "material_receipts", dict(
                    project_id=SBX1, staging_id=uid(f"mis:{SBX1}:r10"), challan_no="SCT/2612/0501",
                    vendor_id="V-001", po_number="PO-SBX1-001", material_code="M-OPC53", qty_received=D("300"),
                    unit="BAGS", delivery_timestamp=NOW, unit_conversion_factor=D("1"),
                    received_qty_base_unit=D("300")))
        with pytest.raises(errors.InsufficientPrivilege):
            insert(conn, "material_issues", dict(
                project_id=SBX1, staging_id=uid(f"iss:{SBX1}:i09"), material_code="M-OPC53",
                section_id="SEC-A-FDN", qty_issued_or_consumed=D("20"), unit="BAGS",
                unit_conversion_factor=D("1"), issued_qty_base_unit=D("20"), timestamp=NOW))

    def test_field_role_update_of_ledger_is_silently_filtered(self, conn):
        act_as(conn, "SE-01")
        cur = conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'HOLD_BILLING' WHERE project_id = %s",
                           (SBX1,))
        assert cur.rowcount == 0

    def test_billing_engineer_can_write_ledger(self, conn):
        act_as(conn, "BE-01")
        insert(conn, "emb_entries", emb_row_from_wd12())

    def test_users_see_only_their_projects(self, conn):
        act_as(conn, "SE-01")
        assert fetch(conn, "SELECT project_id FROM public.projects ORDER BY 1") == [(SBX1,)]
        assert fetch(conn, "SELECT count(*) FROM public.emb_entries WHERE project_id = %s", (SBX2,)) == [(0,)]
        assert fetch(conn, "SELECT count(*) FROM public.cutover_project_baseline") == [(0,)]
        act_as(conn, "SE-02")
        assert fetch(conn, "SELECT project_id FROM public.projects ORDER BY 1") == [(SBX2,)]
        act_as(conn, "DIR-01")
        assert fetch(conn, "SELECT project_id FROM public.projects ORDER BY 1") == [(SBX1,), (SBX2,)]

    def test_inactive_user_loses_all_access(self, conn):
        conn.execute("UPDATE public.user_roles SET is_active = false WHERE user_id = %s", (USER_IDS["SE-01"],))
        act_as(conn, "SE-01")
        assert fetch(conn, "SELECT count(*) FROM public.projects") == [(0,)]
        with pytest.raises(errors.InsufficientPrivilege):
            insert(conn, "work_done_staging", pending_work_done_row())

    def test_anon_is_denied(self, conn):
        conn.execute("SET LOCAL ROLE anon")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT count(*) FROM public.projects")

    def test_admin_cannot_escalate_user_to_director(self, conn):
        act_as(conn, "ADM-01")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("UPDATE public.user_roles SET role = 'DIRECTOR' WHERE user_id = %s", (USER_IDS["SK-01"],))

    def test_admin_cannot_edit_own_approval_limit(self, conn):
        act_as(conn, "ADM-01")
        cur = conn.execute("UPDATE public.user_roles SET approval_limit_inr = 99999999 WHERE user_id = %s",
                           (USER_IDS["ADM-01"],))
        assert cur.rowcount == 0

    def test_admin_cannot_update_cutover_anchor(self, conn):
        act_as(conn, "ADM-01")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("UPDATE public.cutover_project_baseline SET opening_billed_amount = 0")


# =========================================================================
# DB-level adversarial checks
# =========================================================================
class TestAdversarialConstraints:
    def test_cutover_trigger_blocks_owner_update_delete_truncate(self, conn):
        for stmt in ("UPDATE public.cutover_project_baseline SET opening_billed_amount = 1",
                     "DELETE FROM public.cutover_material_baseline",
                     "TRUNCATE public.cutover_subcontractor_baseline",
                     "UPDATE public.cutover_section_boq_baseline SET opening_executed_qty = 0"):
            with pytest.raises(errors.RestrictViolation):
                with conn.transaction():
                    conn.execute(stmt)

    def test_cutover_child_requires_day0_anchor(self, conn):
        with pytest.raises(errors.ForeignKeyViolation):
            insert(conn, "cutover_material_baseline",
                   dict(project_id=SBX1, material_code="M-OPC53", opening_stock_qty=D("10")))

    def _staging(self, **overrides):
        row = dict(project_id=SBX1, submitted_by_user_id=USER_IDS["SK-01"], challan_no="SCT/2611/0412",
                   vendor_id="V-001", material_code="M-OPC53", qty_received=D("100"), unit="BAGS",
                   delivery_timestamp=NOW)
        row.update(overrides)
        return row

    def test_duplicate_challan_replay_blocked_in_staging(self, conn):
        with pytest.raises(errors.UniqueViolation):
            insert(conn, "material_inward_staging", self._staging())

    def test_duplicate_challan_blocked_in_ledger(self, conn):
        sid = uid("test:dup-ledger")
        insert(conn, "material_inward_staging", self._staging(staging_id=sid, entry_confirmation_status="REJECTED"))
        with pytest.raises(errors.UniqueViolation):
            insert(conn, "material_receipts", dict(
                project_id=SBX1, staging_id=sid, challan_no="SCT/2611/0412", vendor_id="V-001",
                material_code="M-OPC53", qty_received=D("100"), unit="BAGS", delivery_timestamp=NOW,
                unit_conversion_factor=D("1"), received_qty_base_unit=D("100")))

    def test_rejected_challan_can_be_resubmitted(self, conn):
        first = uid("test:resubmit-1")
        insert(conn, "material_inward_staging", self._staging(staging_id=first, challan_no="SCT/TEST/9001"))
        conn.execute("UPDATE public.material_inward_staging SET entry_confirmation_status = 'REJECTED' "
                     "WHERE staging_id = %s", (first,))
        insert(conn, "material_inward_staging", self._staging(staging_id=uid("test:resubmit-2"),
                                                              challan_no="SCT/TEST/9001"))

    def test_same_challan_number_allowed_for_another_vendor(self, conn):
        insert(conn, "material_inward_staging", self._staging(vendor_id="V-002", material_code="M-FE550D",
                                                              qty_received=D("2"), unit="TON"))

    def test_invalid_billing_hold_status_rejected(self, conn):
        with pytest.raises(errors.CheckViolation):
            conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'ON_HOLD' WHERE project_id = %s", (SBX1,))

    def test_billing_hold_status_defaults_to_ready(self, conn):
        insert(conn, "emb_entries", emb_row_from_wd12())
        assert fetch(conn, "SELECT billing_hold_status FROM public.emb_entries WHERE staging_id = %s",
                     (uid(f"wds:{SBX1}:wd12"),)) == [("READY",)]

    def test_emb_for_unallocated_section_item_rejected(self, conn):
        with pytest.raises(errors.ForeignKeyViolation):
            insert(conn, "emb_entries", emb_row_from_wd12(section_id="SEC-A-TER", boq_item_code="EW-EXC-01"))

    def test_approved_emb_requires_approver(self, conn):
        with pytest.raises(errors.CheckViolation):
            insert(conn, "emb_entries", emb_row_from_wd12(billing_engineer_emb_approval="APPROVED"))

    def test_field_role_cannot_hold_approval_limit(self, conn):
        with pytest.raises(errors.CheckViolation):
            conn.execute("UPDATE public.user_roles SET approval_limit_inr = 1000 WHERE user_id = %s",
                         (USER_IDS["SE-01"],))


# =========================================================================
# Seed integrity (both sandboxes)
# =========================================================================
BOTH = pytest.mark.parametrize("project_id", [SBX1, SBX2])


class TestSeedIntegrity:
    def test_seed_shapes(self, conn):
        assert fetch(conn, "SELECT count(*) FROM public.master_boq WHERE project_id = %s", (SBX1,)) == [(42,)]
        assert fetch(conn, "SELECT count(*) FROM public.custom_sections WHERE project_id = %s", (SBX1,)) == [(9,)]
        assert fetch(conn, "SELECT count(*) FROM public.vendors") == [(5,)]
        for t in ("cutover_project_baseline", "cutover_section_boq_baseline", "cutover_material_baseline",
                  "cutover_subcontractor_baseline"):
            assert fetch(conn, f"SELECT count(*) > 0 FROM public.{t} WHERE project_id = %s", (SBX2,)) == [(True,)]
            assert fetch(conn, f"SELECT count(*) FROM public.{t} WHERE project_id = %s", (SBX1,)) == [(0,)]
        roles = {r[0] for r in fetch(conn, "SELECT role FROM public.user_roles")}
        assert roles == {"DIRECTOR", "ADMIN", "BILLING_ENGINEER", "SITE_ENGINEER", "STOREKEEPER",
                         "SUPERVISOR", "OPERATOR"}

    @pytest.mark.parametrize("project_id, expected", [(SBX1, D("35000000.00")), (SBX2, D("25000000.00"))])
    def test_boq_total_equals_contract_value(self, conn, project_id, expected):
        (contract,) = fetch(conn, "SELECT contract_value FROM public.projects WHERE project_id = %s", (project_id,))[0]
        assert isinstance(contract, Decimal) and contract == expected
        items = fetch(conn, "SELECT contracted_qty, unit_rate FROM public.master_boq WHERE project_id = %s",
                      (project_id,))
        assert sum((q2(q * r) for q, r in items), D(0)) == contract

    @BOTH
    def test_section_ceilings_sum_to_contracted_qty(self, conn, project_id):
        rows = fetch(conn, """SELECT b.boq_item_code, b.contracted_qty, coalesce(sum(a.section_allocated_qty_ceiling), 0)
                              FROM public.master_boq b
                              LEFT JOIN public.section_boq_allocations a
                                ON a.project_id = b.project_id AND a.boq_item_code = b.boq_item_code
                              WHERE b.project_id = %s GROUP BY 1, 2""", (project_id,))
        assert [(c, q, s) for c, q, s in rows if q != s] == []

    @BOTH
    def test_allocations_only_on_leaf_sections(self, conn, project_id):
        rows = fetch(conn, """SELECT DISTINCT a.section_id FROM public.section_boq_allocations a
                              JOIN public.custom_sections c
                                ON c.project_id = a.project_id AND c.parent_section_id = a.section_id
                              WHERE a.project_id = %s""", (project_id,))
        assert rows == []

    @BOTH
    def test_wbs_planned_value_sums_to_bac(self, conn, project_id):
        (bac, pv) = fetch(conn, """SELECT p.budget_at_completion, sum(w.planned_value_curve)
                                   FROM public.projects p JOIN public.wbs_activities w USING (project_id)
                                   WHERE p.project_id = %s GROUP BY 1""", (project_id,))[0]
        assert pv == bac

    @BOTH
    def test_wbs_dependency_graph_is_acyclic(self, conn, project_id):
        nodes = {r[0] for r in fetch(conn, "SELECT wbs_code FROM public.wbs_activities WHERE project_id = %s",
                                     (project_id,))}
        edges = fetch(conn, "SELECT predecessor_wbs_code, wbs_code FROM public.wbs_dependencies WHERE project_id = %s",
                      (project_id,))
        indeg = {n: 0 for n in nodes}
        succ = defaultdict(list)
        for p, s in edges:
            succ[p].append(s)
            indeg[s] += 1
        queue = deque(n for n, d in indeg.items() if d == 0)
        visited = 0
        while queue:
            n = queue.popleft()
            visited += 1
            for s in succ[n]:
                indeg[s] -= 1
                if indeg[s] == 0:
                    queue.append(s)
        assert visited == len(nodes), "cycle detected in WBS dependencies"

    def test_cutover_anchors_tie_out(self, conn):
        over = fetch(conn, """SELECT c.section_id, c.boq_item_code FROM public.cutover_section_boq_baseline c
                              JOIN public.section_boq_allocations a USING (project_id, section_id, boq_item_code)
                              WHERE c.project_id = %s AND c.opening_executed_qty > a.section_allocated_qty_ceiling""",
                     (SBX2,))
        assert over == []
        executed = fetch(conn, """SELECT c.opening_executed_qty, b.unit_rate FROM public.cutover_section_boq_baseline c
                                  JOIN public.master_boq b USING (project_id, boq_item_code)
                                  WHERE c.project_id = %s""", (SBX2,))
        executed_value = sum((q2(q * r) for q, r in executed), D(0))
        billed, cost, retention, advance = fetch(conn, """
            SELECT opening_billed_amount, opening_actual_cost_spent, opening_locked_retention,
                   opening_client_advance_balance FROM public.cutover_project_baseline WHERE project_id = %s""",
                                                 (SBX2,))[0]
        assert D(0) < billed <= executed_value
        retention_pcts = {r[0] for r in fetch(conn, "SELECT DISTINCT retention_pct FROM public.master_boq "
                                                    "WHERE project_id = %s", (SBX2,))}
        assert len(retention_pcts) == 1
        assert retention == q2(billed * retention_pcts.pop() / 100)
        (contract, recovery_pct) = fetch(conn, "SELECT contract_value, client_advance_recovery_pct FROM public.projects "
                                               "WHERE project_id = %s", (SBX2,))[0]
        # 10% mobilisation advance received, recovered at client_advance_recovery_pct of billed value
        assert advance == q2(contract * D("10") / 100) - q2(billed * recovery_pct / 100)
        assert D(0) < cost < contract
        subs = fetch(conn, """SELECT c.subcontractor_id FROM public.cutover_subcontractor_baseline c
                              LEFT JOIN public.project_subcontractors p USING (project_id, subcontractor_id)
                              WHERE c.project_id = %s AND p.subcontractor_id IS NULL""", (SBX2,))
        assert subs == []

    @BOTH
    def test_no_negative_stock_running_balance(self, conn, project_id):
        opening = dict(fetch(conn, "SELECT material_code, opening_stock_qty FROM public.cutover_material_baseline "
                                   "WHERE project_id = %s", (project_id,)))
        events = fetch(conn, """
            SELECT material_code, delivery_timestamp AS ts, received_qty_base_unit AS qty FROM public.material_receipts
             WHERE project_id = %(p)s
            UNION ALL
            SELECT material_code, "timestamp", -issued_qty_base_unit FROM public.material_issues
             WHERE project_id = %(p)s
            ORDER BY 2""", {"p": project_id})
        balance = defaultdict(lambda: D(0), opening)
        for material, ts, qty in events:
            balance[material] += qty
            assert balance[material] >= 0, f"negative stock for {material} at {ts}: {balance[material]}"
        assert all(isinstance(v, Decimal) for v in balance.values())

    @BOTH
    def test_ledger_quantities_normalized_via_conversion_table(self, conn, project_id):
        conv = {(m, u): f for m, u, f in fetch(conn, """SELECT material_code, from_unit, unit_conversion_factor
                                                       FROM public.material_unit_conversions WHERE project_id = %s""",
                                                 (project_id,))}
        for m, qty, unit, wb, factor, base in fetch(conn, """
                SELECT material_code, qty_received, unit, weighbridge_net_weight, unit_conversion_factor,
                       received_qty_base_unit FROM public.material_receipts WHERE project_id = %s""", (project_id,)):
            source_unit, source_qty = (unit, qty) if qty is not None else ("KG", wb)
            assert factor == conv[(m, source_unit)]
            assert base == normalize_to_base_unit(source_qty, factor)
        for m, qty, unit, factor, base in fetch(conn, """
                SELECT material_code, qty_issued_or_consumed, unit, unit_conversion_factor, issued_qty_base_unit
                FROM public.material_issues WHERE project_id = %s""", (project_id,)):
            assert factor == conv[(m, unit)]
            assert base == normalize_to_base_unit(qty, factor)
        bases = fetch(conn, """SELECT m.material_code FROM public.materials m
                               LEFT JOIN public.material_unit_conversions c
                                 ON c.project_id = m.project_id AND c.material_code = m.material_code
                                AND c.from_unit = m.base_material_unit AND c.unit_conversion_factor = 1
                               WHERE m.project_id = %s AND c.material_code IS NULL""", (project_id,))
        assert bases == [], "every material needs an identity factor for its base unit"

    def test_known_conversion_paths(self, conn):
        got = dict(fetch(conn, "SELECT challan_no, received_qty_base_unit FROM public.material_receipts"))
        assert got["SCT/2611/0448"] == D("200.000")      # 10 MT cement -> BAGS
        assert got["SSS/WB/77120"] == D("8.450")         # 8450 KG weighbridge -> TON
        assert got["SAM/1122/031"] == D("16.990")        # 6 BRASS M-sand -> CUM
        assert got["AAC/CH/2305"] == D("48.000")         # 2000 NOS AAC -> CUM
        assert got["AAC/CH/2291"] == D("100.000")        # 110 KG admixture -> LITERS
        assert got["FUEL/1002/044"] == D("600.000")      # 0.6 KL HSD -> LITERS

    @BOTH
    def test_emb_quantities_cumulatives_and_ceilings(self, conn, project_id):
        opening = {(s, b): q for s, b, q in fetch(conn, """
            SELECT section_id, boq_item_code, opening_executed_qty FROM public.cutover_section_boq_baseline
            WHERE project_id = %s""", (project_id,))}
        ceilings = {(s, b): c for s, b, c in fetch(conn, """
            SELECT section_id, boq_item_code, section_allocated_qty_ceiling FROM public.section_boq_allocations
            WHERE project_id = %s""", (project_id,))}
        running = defaultdict(lambda: D(0), opening)
        rows = fetch(conn, """SELECT section_id, boq_item_code, entry_type, length_m, breadth_m, depth_or_height_m,
                                     count_or_raw_qty, computed_qty, cumulative_qty
                              FROM public.emb_entries WHERE project_id = %s ORDER BY "timestamp" """, (project_id,))
        assert rows
        for s, b, etype, l, br, d, n, computed, cumulative in rows:
            assert computed == compute_line_qty(l, br, d, n)
            running[(s, b)] += computed if etype == "ADD" else -computed
            assert cumulative == running[(s, b)]
            assert D(0) <= cumulative <= ceilings[(s, b)]

    @BOTH
    def test_staging_and_ledger_link_without_orphans(self, conn, project_id):
        p = {"p": project_id}
        for staging, ledger in (("work_done_staging", "emb_entries"), ("material_inward_staging", "material_receipts"),
                                ("material_issue_staging", "material_issues"),
                                ("attendance_staging", "attendance_register"),
                                ("machinery_log_staging", "machinery_logs"),
                                ("site_indent_staging", "site_indents"), ("hindrance_staging", "hindrance_log"),
                                ("qa_qc_staging", "qa_qc_checks")):
            confirmed_without_ledger = fetch(conn, f"""
                SELECT s.staging_id FROM public.{staging} s LEFT JOIN public.{ledger} l USING (staging_id)
                WHERE s.project_id = %(p)s AND s.entry_confirmation_status = 'CONFIRMED' AND l.staging_id IS NULL""", p)
            ledger_without_confirmed = fetch(conn, f"""
                SELECT l.staging_id FROM public.{ledger} l JOIN public.{staging} s USING (staging_id)
                WHERE l.project_id = %(p)s AND s.entry_confirmation_status <> 'CONFIRMED'""", p)
            assert confirmed_without_ledger == [] and ledger_without_confirmed == [], staging
        for staging in ("work_done_staging", "material_issue_staging", "attendance_staging",
                        "machinery_log_staging", "site_indent_staging", "hindrance_staging", "qa_qc_staging"):
            unresolved_confirmed = fetch(conn, f"""SELECT staging_id FROM public.{staging}
                                                   WHERE project_id = %(p)s AND section_id IS NULL
                                                     AND entry_confirmation_status = 'CONFIRMED'""", p)
            assert unresolved_confirmed == []
        mismatched_vendor = fetch(conn, """SELECT r.challan_no FROM public.material_receipts r
                                           JOIN public.purchase_orders po USING (project_id, po_number)
                                           WHERE r.project_id = %(p)s AND po.vendor_id <> r.vendor_id""", p)
        material_not_on_po = fetch(conn, """SELECT r.challan_no FROM public.material_receipts r
                                            LEFT JOIN public.purchase_order_lines l
                                              USING (project_id, po_number, material_code)
                                            WHERE r.project_id = %(p)s AND l.po_number IS NULL""", p)
        assert mismatched_vendor == [] and material_not_on_po == []

    @BOTH
    def test_rcc_entries_carry_pour_batch_and_ready_status(self, conn, project_id):
        rows = fetch(conn, """SELECT boq_item_code, pour_batch_id, billing_hold_status FROM public.emb_entries
                              WHERE project_id = %s""", (project_id,))
        for code, pour, hold in rows:
            assert hold == "READY"
            assert (pour is not None) == code.startswith("RCC-")

    def test_decimal_round_trip_precision(self, conn):
        (amount, qty) = fetch(conn, """SELECT opening_billed_amount, (SELECT received_qty_base_unit
                                       FROM public.material_receipts WHERE challan_no = 'SAM/1122/031')
                                       FROM public.cutover_project_baseline""")[0]
        assert isinstance(amount, Decimal) and amount.as_tuple().exponent == -2
        assert isinstance(qty, Decimal) and qty.as_tuple().exponent == -3


# =========================================================================
# Models, engine helpers and fixture determinism
# =========================================================================
class TestModelsAndEngine:
    def test_one_model_per_table(self):
        assert {m.TABLE for m in ALL_MODELS} == EXPECTED_TABLES
        assert len(ALL_MODELS) == len(EXPECTED_TABLES)

    def test_model_fields_match_db_columns(self, conn):
        for model in ALL_MODELS:
            cols = fetch(conn, """SELECT column_name, is_nullable, column_default FROM information_schema.columns
                                  WHERE table_schema = 'public' AND table_name = %s""", (model.TABLE,))
            names = {c[0] for c in cols}
            required = {c[0] for c in cols if c[1] == "NO" and c[2] is None}
            fields = set(model.model_fields)
            assert fields <= names, f"{model.__name__} has fields not in {model.TABLE}: {fields - names}"
            assert required <= fields, f"{model.__name__} misses required columns: {required - fields}"

    def _project_kwargs(self, **overrides):
        kw = dict(project_id="P-X", entity_or_division_id="E", project_name="x", client_name="y",
                  client_category="GOVT_PSU", contract_value=D("100.00"), start_date="2026-01-01",
                  planned_duration_days=10, budget_at_completion=D("90.00"), client_payment_credit_days=0,
                  client_advance_recovery_pct=D("0"), defect_liability_period_months=0, tds_pct=D("2"),
                  gst_tds_pct=D("2"), bocw_cess_pct=D("1"))
        kw.update(overrides)
        return kw

    def test_valid_project_accepts_decimal_int_and_str(self):
        Project(**self._project_kwargs(contract_value="100.50", budget_at_completion=90))

    @pytest.mark.parametrize("field", ["contract_value", "budget_at_completion", "tds_pct"])
    def test_float_rejected_for_money_and_pct(self, field):
        with pytest.raises(ValidationError, match="float is not allowed"):
            Project(**self._project_kwargs(**{field: 3.5}))

    def test_float_rejected_for_quantity(self):
        with pytest.raises(ValidationError, match="float is not allowed"):
            MasterBoqItem(project_id="P", boq_item_code="X", item_description="d", unit="CUM",
                          contracted_qty=1.5, unit_rate=D("1.00"), gst_slab=D("18"), retention_pct=D("5"))

    def test_excess_money_precision_rejected(self):
        with pytest.raises(ValidationError):
            Project(**self._project_kwargs(contract_value=D("100.005")))

    def test_invalid_gst_slab_rejected(self):
        with pytest.raises(ValidationError):
            MasterBoqItem(project_id="P", boq_item_code="X", item_description="d", unit="CUM",
                          contracted_qty=D("1"), unit_rate=D("1.00"), gst_slab=D("15"), retention_pct=D("5"))

    @pytest.mark.parametrize("qty, factor, expected", [
        ("6", "2.831685", "16.990"),     # BRASS -> CUM
        ("10", "20", "200.000"),         # MT -> BAGS
        ("8450", "0.001", "8.450"),      # KG -> TON
        ("110", "0.909091", "100.000"),  # KG -> LITERS (admixture density)
        ("0.6", "1000", "600.000"),      # KL -> LITERS
        ("1.0005", "1", "1.001"),        # HALF_UP rounding
    ])
    def test_normalize_to_base_unit_parity(self, qty, factor, expected):
        assert normalize_to_base_unit(D(qty), D(factor)) == D(expected)

    def test_normalize_rejects_float_and_bad_factor(self):
        with pytest.raises(TypeError):
            normalize_to_base_unit(1.5, D("1"))
        with pytest.raises(ValueError):
            normalize_to_base_unit(D("1"), D("0"))

    @pytest.mark.parametrize("args, expected", [
        (dict(count_or_raw_qty=D("24"), length_m=D("1.800"), breadth_m=D("1.800"), depth_or_height_m=D("0.450")),
         "34.992"),
        (dict(length_m=D("24.000"), breadth_m=D("12.000")), "288.000"),
        (dict(count_or_raw_qty=D("3.850")), "3.850"),
        (dict(count_or_raw_qty=D("4"), length_m=D("1.000"), breadth_m=D("0.230"), depth_or_height_m=D("2.100")),
         "1.932"),
    ])
    def test_compute_line_qty_parity(self, args, expected):
        assert compute_line_qty(**args) == D(expected)

    def test_compute_line_qty_rejects_empty_and_float(self):
        with pytest.raises(ValueError):
            compute_line_qty()
        with pytest.raises(TypeError):
            compute_line_qty(length_m=2.5)

    def test_fixtures_are_deterministic_and_committed(self):
        first = [fx.to_json() for fx in build_all()]
        second = [fx.to_json() for fx in build_all()]
        assert first == second
        for fx in first:
            on_disk = json.loads((ROOT / "fixtures" / f"{fx['fixture']}.json").read_text(encoding="utf-8"))
            assert on_disk == fx, f"fixtures/{fx['fixture']}.json is stale; regenerate it"
