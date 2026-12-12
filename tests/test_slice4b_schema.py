"""Slice 4B schema tests (migration 0013): PO approval authority, VO signature trigger, approval inbox tables,
the locked-down LangGraph checkpoint schema, and the 'unapproved PO is not stock on order' rule.

Database-backed; every test runs in the rolled-back `conn` fixture, so nothing persists.
"""
import uuid
from datetime import date
from decimal import Decimal

import psycopg
import pytest
from pydantic import ValidationError

from app.db import acting_as, fetch_all, fetch_one
from app.models import PurchaseOrder
from app.services.stock_status import load_stock_status
from scripts.generate_fake_project import SBX1, SBX2, USER_IDS

D = Decimal
AS_OF = date(2026, 12, 12)
RESTRICT = psycopg.errors.RestrictViolation


def make_po(conn, creator: str, number: str, qty: str, rate: str, material: str = "M-AAC", vendor: str = "V-004",
            lines: bool = True) -> None:
    with acting_as(conn, USER_IDS[creator]):
        conn.execute("""INSERT INTO public.purchase_orders (project_id, po_number, po_date, vendor_id, created_by_user_id)
                        VALUES (%s, %s, %s, %s, %s)""", (SBX1, number, AS_OF, vendor, USER_IDS[creator]))
        if lines:
            conn.execute("""INSERT INTO public.purchase_order_lines (project_id, po_number, material_code, po_qty, po_unit_rate)
                            VALUES (%s, %s, %s, %s, %s)""", (SBX1, number, material, D(qty), D(rate)))


def approve_as(conn, caller: str, number: str, approver: str = None) -> int:
    approver = approver or caller
    with acting_as(conn, USER_IDS[caller]):
        return conn.execute(
            """UPDATE public.purchase_orders SET po_approval_status = 'APPROVED', approved_by_user_id = %s,
               approved_at = now() WHERE project_id = %s AND po_number = %s""",
            (USER_IDS[approver], SBX1, number)).rowcount


def status_of(conn, number: str) -> str:
    return fetch_one(conn, "SELECT po_approval_status FROM public.purchase_orders WHERE project_id = %s AND po_number = %s",
                     (SBX1, number))["po_approval_status"]


# =========================================================================
# Purchase order approval authority
# =========================================================================
class TestPurchaseOrderApproval:
    def test_seeded_pos_are_approved_with_an_approver(self, conn):
        rows = fetch_all(conn, "SELECT po_approval_status, approved_by_user_id, approved_at FROM public.purchase_orders")
        assert rows and {r["po_approval_status"] for r in rows} == {"APPROVED"}
        assert all(r["approved_by_user_id"] == USER_IDS["DIR-01"] and r["approved_at"] for r in rows)

    def test_new_po_starts_pending_approval(self, conn):
        make_po(conn, "BE-01", "PO-T-001", "10", "100.00")
        assert status_of(conn, "PO-T-001") == "PENDING_APPROVAL"

    def test_authenticated_cannot_create_a_po_already_approved(self, conn):
        with pytest.raises(RESTRICT, match="created as PENDING_APPROVAL"):
            with acting_as(conn, USER_IDS["DIR-01"]):
                conn.execute("""INSERT INTO public.purchase_orders (project_id, po_number, po_date, vendor_id,
                                po_approval_status, approved_by_user_id, approved_at)
                                VALUES (%s, 'PO-T-002', %s, 'V-004', 'APPROVED', %s, now())""",
                             (SBX1, AS_OF, USER_IDS["DIR-01"]))

    def test_field_role_cannot_create_a_po(self, conn):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            make_po(conn, "SE-01", "PO-T-003", "1", "1.00")

    def test_billing_engineer_approves_within_their_limit(self, conn):
        make_po(conn, "BE-01", "PO-T-010", "30", "5000.00")           # 150000.00 <= BE limit 200000.00
        assert approve_as(conn, "BE-01", "PO-T-010") == 1
        assert status_of(conn, "PO-T-010") == "APPROVED"

    def test_billing_engineer_blocked_over_their_limit(self, conn):
        make_po(conn, "BE-01", "PO-T-011", "50", "5000.00")           # 250000.00 > 200000.00
        with pytest.raises(RESTRICT, match="exceeds the approver approval_limit_inr"):
            approve_as(conn, "BE-01", "PO-T-011")
        assert status_of(conn, "PO-T-011") == "PENDING_APPROVAL"

    def test_admin_blocked_above_cap_and_director_succeeds(self, conn):
        make_po(conn, "BE-01", "PO-T-012", "120", "5000.00")          # 600000.00 > ADMIN limit 500000.00
        with pytest.raises(RESTRICT, match="Director approval needed"):
            approve_as(conn, "ADM-01", "PO-T-012")
        assert approve_as(conn, "DIR-01", "PO-T-012") == 1

    def test_admin_may_approve_exactly_at_the_cap(self, conn):
        make_po(conn, "BE-01", "PO-T-013", "100", "5000.00")          # 500000.00 == ADMIN limit
        assert approve_as(conn, "ADM-01", "PO-T-013") == 1

    def test_line_totals_are_rounded_per_line_before_the_limit_check(self, conn):
        # 3.333 x 60000.01 = 199,800.03333 -> 199800.03 ; two such lines = 399600.06 > 200000.00 for BE
        make_po(conn, "BE-01", "PO-T-014", "3.333", "60000.01")
        with acting_as(conn, USER_IDS["BE-01"]):
            conn.execute("""INSERT INTO public.purchase_order_lines (project_id, po_number, material_code, po_qty, po_unit_rate)
                            VALUES (%s, 'PO-T-014', 'M-HSD', 3.333, 60000.01)""", (SBX1,))
        with pytest.raises(RESTRICT, match="exceeds"):
            approve_as(conn, "BE-01", "PO-T-014")

    def test_approver_must_be_the_signed_in_user(self, conn):
        make_po(conn, "BE-01", "PO-T-015", "10", "100.00")
        with pytest.raises(RESTRICT, match="must be the approving user"):
            approve_as(conn, "BE-01", "PO-T-015", approver="DIR-01")

    def test_po_without_lines_cannot_be_approved(self, conn):
        make_po(conn, "BE-01", "PO-T-016", "1", "1.00", lines=False)
        with pytest.raises(RESTRICT, match="without lines"):
            approve_as(conn, "DIR-01", "PO-T-016")

    def test_a_decided_po_cannot_change_status(self, conn):
        make_po(conn, "BE-01", "PO-T-017", "10", "100.00")
        approve_as(conn, "BE-01", "PO-T-017")
        with pytest.raises(RESTRICT, match="cannot change its approval status"):
            with acting_as(conn, USER_IDS["DIR-01"]):
                conn.execute("UPDATE public.purchase_orders SET po_approval_status = 'REJECTED' "
                             "WHERE project_id = %s AND po_number = 'PO-T-017'", (SBX1,))

    def test_lines_of_an_approved_po_are_locked(self, conn):
        make_po(conn, "BE-01", "PO-T-018", "10", "100.00")
        approve_as(conn, "BE-01", "PO-T-018")
        with pytest.raises(RESTRICT, match="cannot be changed"):
            with acting_as(conn, USER_IDS["BE-01"]):
                conn.execute("UPDATE public.purchase_order_lines SET po_unit_rate = 1.00 "
                             "WHERE project_id = %s AND po_number = 'PO-T-018'", (SBX1,))
        with pytest.raises(RESTRICT, match="cannot be changed"):
            with acting_as(conn, USER_IDS["BE-01"]):
                conn.execute("""INSERT INTO public.purchase_order_lines (project_id, po_number, material_code, po_qty, po_unit_rate)
                                VALUES (%s, 'PO-T-018', 'M-HSD', 1, 1.00)""", (SBX1,))

    def test_lines_of_a_pending_po_can_still_be_edited(self, conn):
        make_po(conn, "BE-01", "PO-T-019", "10", "100.00")
        with acting_as(conn, USER_IDS["BE-01"]):
            assert conn.execute("UPDATE public.purchase_order_lines SET po_qty = 12 WHERE project_id = %s "
                                "AND po_number = 'PO-T-019'", (SBX1,)).rowcount == 1

    def test_model_requires_an_approver_when_approved(self):
        with pytest.raises(ValidationError, match="approved_by_user_id and approved_at"):
            PurchaseOrder(project_id=SBX1, po_number="X", po_date=AS_OF, vendor_id="V-1", po_approval_status="APPROVED")


class TestUnapprovedPoIsNotStockOnOrder:
    def test_pending_po_does_not_suppress_the_reorder_alert_until_approved(self, conn):
        before = load_stock_status(conn, SBX1, "M-AAC", AS_OF).open_po_pending_qty
        make_po(conn, "BE-01", "PO-T-020", "40", "4300.00")           # 40 x 4300.00 = 172000.00 <= BE limit
        assert load_stock_status(conn, SBX1, "M-AAC", AS_OF).open_po_pending_qty == before
        approve_as(conn, "BE-01", "PO-T-020")
        assert load_stock_status(conn, SBX1, "M-AAC", AS_OF).open_po_pending_qty == before + D("40.000")


# =========================================================================
# Variation order signature trigger
# =========================================================================
class TestVariationOrderSignature:
    def _vo(self, conn):
        return fetch_one(conn, "SELECT variation_order_id FROM public.variation_orders WHERE project_id = %s "
                               "AND variation_order_signed_rate IS NULL LIMIT 1", (SBX1,))["variation_order_id"]

    SIGN = ("UPDATE public.variation_orders SET variation_order_signed_rate = 640.00, signed_by_user_id = %s, "
            "signed_at = now() WHERE variation_order_id = %s")

    def test_non_director_signer_is_refused_even_for_the_service_connection(self, conn):
        with pytest.raises(RESTRICT, match="only by an active DIRECTOR"):
            conn.execute(self.SIGN, (USER_IDS["ADM-01"], self._vo(conn)))

    def test_director_signs_and_the_rate_can_never_be_removed(self, conn):
        vo = self._vo(conn)
        with acting_as(conn, USER_IDS["DIR-01"]):
            assert conn.execute(self.SIGN, (USER_IDS["DIR-01"], vo)).rowcount == 1
        with pytest.raises(RESTRICT, match="cannot be removed"):
            conn.execute("UPDATE public.variation_orders SET variation_order_signed_rate = NULL, "
                         "signed_by_user_id = NULL, signed_at = NULL WHERE variation_order_id = %s", (vo,))

    def test_director_cannot_sign_in_someone_elses_name(self, conn):
        second = uuid.UUID(int=99)
        conn.execute("""INSERT INTO public.user_roles (user_id, entity_or_division_id, full_name, role,
                        approval_limit_inr, whatsapp_phone_e164)
                        SELECT %s, entity_or_division_id, 'Second Director', 'DIRECTOR', 1000000.00, '+919000019999'
                        FROM public.user_roles WHERE user_id = %s""", (second, USER_IDS["DIR-01"]))
        with pytest.raises(RESTRICT, match="must be the signing user"):
            with acting_as(conn, USER_IDS["DIR-01"]):          # signed in as DIR-01, naming the second director
                conn.execute(self.SIGN, (second, self._vo(conn)))


# =========================================================================
# Approval inbox tables
# =========================================================================
def _request(conn, subject="PO-X", status="PENDING", project=SBX1, gate="PURCHASE_ORDER", decided=None):
    rid = uuid.uuid4()
    conn.execute("""INSERT INTO public.approval_requests (approval_request_id, project_id, gate_type, subject_ref,
                    thread_id, status, requested_by_user_id, decided_by_user_id, decided_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s::uuid IS NULL THEN NULL ELSE now() END)""",
                 (rid, project, gate, subject, str(rid), status, USER_IDS["BE-01"], decided, decided))
    return rid


class TestApprovalTables:
    def test_office_member_reads_and_field_role_does_not(self, conn):
        _request(conn)
        _request(conn, subject="PO-Y", project=SBX2)
        with acting_as(conn, USER_IDS["BE-01"]):
            assert conn.execute("SELECT count(*) FROM public.approval_requests").fetchone()[0] == 2
        with acting_as(conn, USER_IDS["SE-01"]):
            assert conn.execute("SELECT count(*) FROM public.approval_requests").fetchone()[0] == 0

    def test_authenticated_has_no_write_privilege(self, conn):
        _request(conn)
        for sql in ("INSERT INTO public.approval_requests (project_id, gate_type, subject_ref, thread_id, "
                    "requested_by_user_id) VALUES ('%s', 'RA_BILL', 'RA-01', 't', '%s')" % (SBX1, USER_IDS["BE-01"]),
                    "UPDATE public.approval_requests SET status = 'APPROVED'",
                    "DELETE FROM public.approval_requests",
                    "UPDATE public.approval_decisions SET note = 'x'"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with acting_as(conn, USER_IDS["DIR-01"]):
                    conn.execute(sql)

    def test_only_one_pending_request_per_subject(self, conn):
        first = _request(conn, subject="RA-01", gate="RA_BILL")
        with pytest.raises(psycopg.errors.UniqueViolation):
            with conn.transaction():
                _request(conn, subject="RA-01", gate="RA_BILL")
        # once the first is decided, the same subject may be raised again
        conn.execute("UPDATE public.approval_requests SET status = 'REJECTED', decided_by_user_id = %s, "
                     "decided_at = now() WHERE approval_request_id = %s", (USER_IDS["DIR-01"], first))
        _request(conn, subject="RA-01", gate="RA_BILL")
        assert conn.execute("SELECT count(*) FROM public.approval_requests WHERE subject_ref = 'RA-01' "
                            "AND status = 'PENDING'").fetchone()[0] == 1

    def test_decided_request_needs_a_decider(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                _request(conn, status="APPROVED", decided=None)

    def test_decision_idempotency_key_is_unique(self, conn):
        rid = _request(conn)
        insert = ("INSERT INTO public.approval_decisions (approval_request_id, project_id, idempotency_key, "
                  "decided_by_user_id, decision, request_hash) VALUES (%s, %s, 'key-1', %s, 'APPROVE', %s)")
        conn.execute(insert, (rid, SBX1, USER_IDS["DIR-01"], "a" * 64))
        with pytest.raises(psycopg.errors.UniqueViolation):
            with conn.transaction():
                conn.execute(insert, (rid, SBX1, USER_IDS["DIR-01"], "a" * 64))


# =========================================================================
# LangGraph checkpoint schema (Security Lock #1 for non-public schemas)
# =========================================================================
class TestLanggraphSchema:
    TABLES = {"checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes"}

    def test_tables_exist_with_rls_enabled(self, conn):
        rows = fetch_all(conn, """SELECT c.relname, c.relrowsecurity FROM pg_class c
                                  WHERE c.relnamespace = 'langgraph'::regnamespace AND c.relkind = 'r'""")
        assert {r["relname"] for r in rows} == self.TABLES
        assert all(r["relrowsecurity"] for r in rows)

    @pytest.mark.parametrize("role", ["anon", "authenticated"])
    def test_client_roles_have_no_access(self, conn, role):
        assert conn.execute("SELECT has_schema_privilege(%s, 'langgraph', 'USAGE')", (role,)).fetchone()[0] is False
        for table in self.TABLES:
            for priv in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                assert conn.execute("SELECT has_table_privilege(%s, %s, %s)",
                                    (role, f"langgraph.{table}", priv)).fetchone()[0] is False

    def test_saver_migrations_are_pre_recorded(self, conn):
        assert [r[0] for r in conn.execute("SELECT v FROM langgraph.checkpoint_migrations ORDER BY v").fetchall()] \
            == list(range(10))

    def test_frozen_ddl_matches_the_installed_library(self):
        from langgraph.checkpoint.postgres.base import BasePostgresSaver
        assert len(BasePostgresSaver.MIGRATIONS) == 10, \
            "langgraph-checkpoint-postgres added checkpoint migrations: ship them in a new Alembic revision"
