"""Slice 4B approval gates (LangGraph interrupt() + PostgresSaver) over the existing approval primitives.

Most tests run the whole GateService on ONE shared connection inside the rolled-back `conn` transaction, so every
domain row the graph writes disappears with the test; only the LangGraph checkpoint rows (which the saver commits
through its own pool) are deleted explicitly. The concurrency test commits for real and cleans up after itself.
"""
import threading
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest

from app.db import connect, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import IST
from app.models.stream1_work_done import WorkDoneStaging
from app.services.actors import load_actor
from app.services.promotion import approve_qa_qc
from app.services.purchase_orders import PoLineInput, create_purchase_order
from app.services.ra_bills import draft_ra_bill
from app.services.common import UserError
from app.webhook.dispatcher import _handle_action
from app.webhook.senders import lookup_sender
from app.workflows.checkpointer import open_checkpointer
from app.workflows.gates import Conflict, Forbidden, GateService, Refused
from app.jobs.scheduler import JOB_LOCK_KEYS, JobContext, Scheduler, run_job
from scripts.generate_fake_project import SBX1, SBX2, USER_IDS
from test_slice4a_workflows import AS_OF, confirmed_cube, material_invoice

D = Decimal
PHONE = {"DIR-01": "+919000010001", "ADM-01": "+919000010002", "BE-01": "+919000010003",
         "SE-01": "+919000010004"}


class FakeWhatsApp:
    def __init__(self):
        self.sent = []

    def get_media(self, media_id):
        raise NotImplementedError

    def send_text(self, to, body):
        self.sent.append(("text", to, body, ()))

    def send_buttons(self, to, body, buttons):
        self.sent.append(("buttons", to, body, tuple(buttons)))

    def send_list(self, to, body, button_label, rows):
        self.sent.append(("list", to, body, tuple(rows)))

    def buttons_to(self):
        return {s[1] for s in self.sent if s[0] == "buttons"}


def shared(conn):
    @contextmanager
    def connect_shared():
        yield conn
    return connect_shared


@pytest.fixture
def env(conn, seeded_db):
    whatsapp = FakeWhatsApp()
    made = []

    def make():
        svc = GateService(shared(conn), whatsapp, open_checkpointer)
        made.append(svc)
        return svc

    e = SimpleNamespace(conn=conn, wa=whatsapp, make=make, svc=make())
    yield e
    threads = [r[0] for r in conn.execute("SELECT approval_request_id::text FROM public.approval_requests").fetchall()]
    for svc in made:
        svc.close()
    with psycopg.connect(seeded_db, autocommit=True, prepare_threshold=None) as c2:
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            c2.execute(f"DELETE FROM langgraph.{table} WHERE thread_id = ANY(%s)", (threads,))


def actor(conn, key):
    return load_actor(conn, USER_IDS[key])


def key():
    return uuid.uuid4().hex


def cfg(rid):
    return {"configurable": {"thread_id": str(rid)}}


def request_row(conn, rid):
    return fetch_one(conn, "SELECT * FROM public.approval_requests WHERE approval_request_id = %s", (rid,))


def po_row(conn, number):
    return fetch_one(conn, "SELECT * FROM public.purchase_orders WHERE project_id = %s AND po_number = %s",
                     (SBX1, number))


def new_po(conn, number, qty, rate="5000.00"):
    return create_purchase_order(conn, USER_IDS["BE-01"], SBX1, AS_OF, po_number=number, vendor_id="V-004",
                                 lines=[PoLineInput("M-AAC", D(qty), D(rate))])


def open_po_gate(env, number, qty, rate="5000.00"):
    new_po(env.conn, number, qty, rate)
    return env.svc.request_gate("PURCHASE_ORDER", SBX1, number, USER_IDS["BE-01"])


# =========================================================================
# Purchase order gate (BILLING_ENGINEER / ADMIN up to their limit, DIRECTOR above)
# =========================================================================
class TestPurchaseOrderGate:
    def test_po_within_limit_notifies_approvers_and_is_approved(self, env):
        rid = open_po_gate(env, "PO-G-001", "30")                       # 30 x 5000.00 = 150000.00
        req = request_row(env.conn, rid)
        assert (req["status"], req["subject_amount_inr"], req["director_only"], req["escalated_to_director"]) \
            == ("PENDING", D("150000.00"), False, False)
        assert req["thread_id"] == str(rid)
        # everyone whose limit covers 150000.00 is asked, with the APV / RJV buttons
        assert env.wa.buttons_to() == {PHONE["DIR-01"], PHONE["ADM-01"], PHONE["BE-01"]}
        assert env.wa.sent[0][3] == ((f"APV:{rid}", "Approve"), (f"RJV:{rid}", "Reject"))
        assert env.svc.graph.get_state(cfg(rid)).next == ("wait",)       # paused at interrupt()

        result = env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", "ok", None, key())
        assert result["status"] == "APPROVED" and result["replayed"] is False
        po = po_row(env.conn, "PO-G-001")
        assert (po["po_approval_status"], po["approved_by_user_id"]) == ("APPROVED", USER_IDS["BE-01"])
        req = request_row(env.conn, rid)
        assert (req["status"], req["decided_by_user_id"], req["decision_note"]) == ("APPROVED", USER_IDS["BE-01"], "ok")
        assert env.svc.graph.get_state(cfg(rid)).next == ()
        assert any(s[0] == "text" and s[1] == PHONE["BE-01"] and "was approved" in s[2] for s in env.wa.sent)

    def test_po_above_every_cap_is_escalated_and_only_a_director_decides(self, env):
        rid = open_po_gate(env, "PO-G-002", "120")                      # 600000.00 > ADMIN 500000.00
        req = request_row(env.conn, rid)
        assert req["escalated_to_director"] is True and req["director_only"] is False
        assert env.wa.buttons_to() == {PHONE["DIR-01"]}
        for role in ("ADM-01", "BE-01"):
            with pytest.raises(Forbidden, match="Director approval needed"):
                env.svc.decide(rid, actor(env.conn, role), "APPROVE", None, None, key())
        assert request_row(env.conn, rid)["status"] == "PENDING"
        assert po_row(env.conn, "PO-G-002")["po_approval_status"] == "PENDING_APPROVAL"
        assert env.conn.execute("SELECT count(*) FROM public.approval_decisions").fetchone()[0] == 0
        assert env.svc.decide(rid, actor(env.conn, "DIR-01"), "APPROVE", None, None, key())["status"] == "APPROVED"
        assert po_row(env.conn, "PO-G-002")["approved_by_user_id"] == USER_IDS["DIR-01"]

    def test_billing_engineer_over_own_cap_is_refused_but_an_admin_can_approve(self, env):
        rid = open_po_gate(env, "PO-G-003", "50")                       # 250000.00: BE cap 200000, ADMIN cap 500000
        assert request_row(env.conn, rid)["escalated_to_director"] is False
        with pytest.raises(Forbidden, match="Ask a colleague with a higher limit"):
            env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())
        assert request_row(env.conn, rid)["escalated_to_director"] is False
        mine = {i["approval_request_id"]: i for i in env.svc.list_inbox(env.conn, actor(env.conn, "BE-01"))}
        assert mine[str(rid)]["can_decide"] is False and "Director approval needed" in mine[str(rid)]["cannot_decide_reason"]
        assert env.svc.decide(rid, actor(env.conn, "ADM-01"), "APPROVE", None, None, key())["status"] == "APPROVED"

    def test_reject_leaves_the_po_rejected_and_not_counted(self, env):
        rid = open_po_gate(env, "PO-G-004", "10")
        assert env.svc.decide(rid, actor(env.conn, "ADM-01"), "REJECT", "wrong vendor", None, key())["status"] == "REJECTED"
        assert po_row(env.conn, "PO-G-004")["po_approval_status"] == "REJECTED"
        assert request_row(env.conn, rid)["decision_note"] == "wrong vendor"

    def test_field_roles_see_nothing_and_cannot_decide(self, env):
        rid = open_po_gate(env, "PO-G-005", "10")
        assert env.svc.list_inbox(env.conn, actor(env.conn, "SE-01")) == []
        with pytest.raises(Forbidden):
            env.svc.decide(rid, actor(env.conn, "SE-01"), "APPROVE", None, None, key())
        with pytest.raises(Forbidden):
            env.svc.get_request(env.conn, actor(env.conn, "SE-01"), rid)

    def test_opening_the_same_gate_twice_returns_the_one_live_request(self, env):
        rid = open_po_gate(env, "PO-G-006", "10")
        again = env.svc.request_gate("PURCHASE_ORDER", SBX1, "PO-G-006", USER_IDS["BE-01"])
        assert again == rid
        assert env.conn.execute("SELECT count(*) FROM public.approval_requests WHERE subject_ref = 'PO-G-006'"
                                ).fetchone()[0] == 1

    def test_po_created_from_an_indent_is_prefilled_but_the_human_wins(self, env):
        indent = fetch_one(env.conn, "SELECT indent_id, material_code, qty_needed_base_unit FROM public.site_indents "
                                     "WHERE project_id = %s ORDER BY indent_id LIMIT 1", (SBX1,))
        made = create_purchase_order(env.conn, USER_IDS["BE-01"], SBX1, AS_OF, source_indent_id=indent["indent_id"],
                                     lines=[PoLineInput(po_unit_rate=D("1.00"))])
        assert made["prefill"]["material_code"] == indent["material_code"]
        line = fetch_one(env.conn, "SELECT * FROM public.purchase_order_lines WHERE project_id = %s AND po_number = %s",
                         (SBX1, made["po_number"]))
        assert line["po_unit_rate"] == D("1.00")                          # typed value beats the last PO rate
        assert line["po_qty"] >= indent["qty_needed_base_unit"]           # quantity pre-filled from the indent
        assert made["po_number"].startswith("PO-DRAFT-")
        with pytest.raises(Exception, match="already has purchase order"):
            create_purchase_order(env.conn, USER_IDS["BE-01"], SBX1, AS_OF, source_indent_id=indent["indent_id"])


# =========================================================================
# Director-only gates
# =========================================================================
class TestDirectorOnlyGates:
    def test_variation_order_rate_is_signed_only_by_a_director(self, env):
        vo = fetch_one(env.conn, "SELECT variation_order_id, executed_qty FROM public.variation_orders "
                                 "WHERE project_id = %s AND variation_order_signed_rate IS NULL LIMIT 1", (SBX1,))
        rid = env.svc.request_gate("VARIATION_ORDER", SBX1, str(vo["variation_order_id"]), USER_IDS["BE-01"],
                                   {"proposed_rate": "640.00"})
        req = request_row(env.conn, rid)
        assert req["director_only"] is True
        assert req["subject_amount_inr"] == (vo["executed_qty"] * D("640.00")).quantize(D("0.01"))
        assert env.wa.buttons_to() == {PHONE["DIR-01"]}
        with pytest.raises(Forbidden, match="DIRECTOR"):
            env.svc.decide(rid, actor(env.conn, "ADM-01"), "APPROVE", None, None, key())
        env.svc.decide(rid, actor(env.conn, "DIR-01"), "APPROVE", None, {"signed_rate": "655.50"}, key())
        signed = fetch_one(env.conn, "SELECT * FROM public.variation_orders WHERE variation_order_id = %s",
                           (vo["variation_order_id"],))
        assert signed["variation_order_signed_rate"] == D("655.50") and signed["signed_by_user_id"] == USER_IDS["DIR-01"]

    def test_ncr_closure_override_releases_the_billing_hold(self, env):
        conn = env.conn
        check = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "22.00", 28))
        held = "SELECT billing_hold_status FROM public.emb_entries WHERE pour_batch_id = %s"
        pour = check.pour_batch_id
        assert fetch_one(conn, held, (pour,))["billing_hold_status"] == "HOLD_BILLING"
        rid = env.svc.request_gate("NCR_CLOSURE", SBX2, check.ncr_id, USER_IDS["BE-01"],
                                   {"corrective_action": "core cutting test passed"})
        for role in ("ADM-01", "BE-01"):
            with pytest.raises(Forbidden):
                env.svc.decide(rid, actor(conn, role), "APPROVE", None, None, key())
        assert fetch_one(conn, held, (pour,))["billing_hold_status"] == "HOLD_BILLING"
        env.svc.decide(rid, actor(conn, "DIR-01"), "APPROVE", None, None, key())
        assert fetch_one(conn, held, (pour,))["billing_hold_status"] == "READY"
        assert fetch_one(conn, "SELECT ncr_closure_signoff, ncr_closed_by_user_id FROM public.qa_qc_checks "
                               "WHERE ncr_id = %s", (check.ncr_id,)) == {
            "ncr_closure_signoff": True, "ncr_closed_by_user_id": USER_IDS["DIR-01"]}

    def test_final_ra_bill_needs_a_director_before_client_dispatch(self, env):
        conn = env.conn
        bill = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        rid = env.svc.request_gate("RA_BILL", SBX2, bill.ra_bill_no, USER_IDS["BE-01"])
        assert request_row(conn, rid)["subject_amount_inr"] == abs(bill.net_receivable_amount)
        with pytest.raises(Forbidden):
            env.svc.decide(rid, actor(conn, "ADM-01"), "APPROVE", None, None, key())
        status = "SELECT ra_bill_approval_status, approved_by_user_id FROM public.ra_bills WHERE project_id = %s AND ra_bill_no = %s"
        assert fetch_one(conn, status, (SBX2, bill.ra_bill_no))["ra_bill_approval_status"] == "DRAFT"
        env.svc.decide(rid, actor(conn, "DIR-01"), "APPROVE", None, None, key())
        assert fetch_one(conn, status, (SBX2, bill.ra_bill_no)) == {
            "ra_bill_approval_status": "DIRECTOR_APPROVED", "approved_by_user_id": USER_IDS["DIR-01"]}


# =========================================================================
# 3-way invoice mismatch gate
# =========================================================================
class TestInvoiceGate:
    def test_matched_invoice_is_approved_within_limit(self, env):
        inv = material_invoice(env.conn, "G-OK")                          # 200 x 395.00 = 79000.00 + 18% GST
        rid = env.svc.request_gate("VENDOR_INVOICE", SBX1, str(inv.vendor_invoice_id), USER_IDS["BE-01"])
        assert request_row(env.conn, rid)["subject_amount_inr"] == D("93220.00")
        assert env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())["status"] == "APPROVED"

    def test_mismatch_pauses_until_a_resolution_note_then_approves(self, env):
        inv = material_invoice(env.conn, "G-QTY", qty="220")
        assert inv.three_way_match_status == "QTY_MISMATCH"
        rid = env.svc.request_gate("VENDOR_INVOICE", SBX1, str(inv.vendor_invoice_id), USER_IDS["BE-01"])
        # a note-less card cannot be approved from WhatsApp: text only, no buttons
        assert not any(s[0] == "buttons" for s in env.wa.sent) and any("dashboard" in s[2] for s in env.wa.sent)
        item = [i for i in env.svc.list_inbox(env.conn, actor(env.conn, "BE-01")) if i["approval_request_id"] == str(rid)][0]
        assert item["requires_resolution_note"] is True

        with pytest.raises(Refused, match="resolution_note"):
            env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())
        assert request_row(env.conn, rid)["status"] == "PENDING"            # the gate stays open
        assert "resolution_note" in request_row(env.conn, rid)["last_error"]
        assert env.svc.graph.get_state(cfg(rid)).next == ("wait",)
        env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", "Vendor credit note #17 issued", None, key())
        row = fetch_one(env.conn, "SELECT invoice_approval_status, resolution_note FROM public.vendor_invoices "
                                  "WHERE vendor_invoice_id = %s", (inv.vendor_invoice_id,))
        assert row == {"invoice_approval_status": "APPROVED", "resolution_note": "Vendor credit note #17 issued"}
        assert request_row(env.conn, rid)["last_error"] is None

    def test_rejecting_a_mismatched_invoice(self, env):
        inv = material_invoice(env.conn, "G-RATE", rate="400.00")
        rid = env.svc.request_gate("VENDOR_INVOICE", SBX1, str(inv.vendor_invoice_id), USER_IDS["BE-01"])
        env.svc.decide(rid, actor(env.conn, "ADM-01"), "REJECT", "rate not agreed", None, key())
        assert fetch_one(env.conn, "SELECT invoice_approval_status FROM public.vendor_invoices WHERE vendor_invoice_id = %s",
                         (inv.vendor_invoice_id,))["invoice_approval_status"] == "REJECTED"


# =========================================================================
# Daily eMB batch
# =========================================================================
def work_row(conn, qty, minute=0):
    row = WorkDoneStaging(project_id=SBX1, submitted_by_user_id=USER_IDS["SE-01"], section_name="foundation A",
                          section_id="SEC-A-FDN", boq_item_code="EW-BKF-01", count_or_raw_qty=D(qty), unit="CUM",
                          timestamp=datetime(2026, 12, 11, 10, minute, tzinfo=IST), entry_confirmation_status="CONFIRMED")
    insert_model(conn, row)
    return row.staging_id


class TestEmbBatchGate:
    def test_batch_is_approved_into_the_emb_ledger_with_running_totals(self, env):
        a, b = work_row(env.conn, "100.000", 0), work_row(env.conn, "50.000", 1)
        rid = env.svc.request_gate("EMB_BATCH", SBX1, "EMB-T-1", USER_IDS["SE-01"],
                                   {"staging_ids": [str(a), str(b)]})
        assert request_row(env.conn, rid)["subject_amount_inr"] == D("24000.00")        # 150.000 x 160.00
        env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())
        rows = fetch_all(env.conn, "SELECT computed_qty, cumulative_qty FROM public.emb_entries WHERE staging_id = ANY(%s) "
                                   "ORDER BY cumulative_qty", ([a, b],))
        assert [(r["computed_qty"], r["cumulative_qty"]) for r in rows] == [(D("100.000"), D("100.000")),
                                                                              (D("50.000"), D("150.000"))]

    def test_ceiling_breach_is_refused_without_partial_writes_and_the_batch_can_be_rejected(self, env):
        ok, over = work_row(env.conn, "100.000", 0), work_row(env.conn, "460.000", 1)        # 560 > ceiling 550
        rid = env.svc.request_gate("EMB_BATCH", SBX1, "EMB-T-2", USER_IDS["SE-01"],
                                   {"staging_ids": [str(ok), str(over)]})
        with pytest.raises(Refused, match="ceiling"):
            env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())
        assert env.conn.execute("SELECT count(*) FROM public.emb_entries WHERE staging_id = ANY(%s)",
                                ([ok, over],)).fetchone()[0] == 0                       # all or nothing
        assert request_row(env.conn, rid)["status"] == "PENDING"
        env.svc.decide(rid, actor(env.conn, "BE-01"), "REJECT", "split the pour entry", None, key())
        assert {r["entry_confirmation_status"] for r in fetch_all(
            env.conn, "SELECT entry_confirmation_status FROM public.work_done_staging WHERE staging_id = ANY(%s)",
            ([ok, over],))} == {"REJECTED"}

    def test_daily_job_batches_each_confirmed_entry_exactly_once(self, env):
        before = {r["staging_id"] for r in fetch_all(env.conn, """
            SELECT s.staging_id FROM public.work_done_staging s WHERE s.project_id = %s
            AND s.entry_confirmation_status = 'CONFIRMED'
            AND NOT EXISTS (SELECT 1 FROM public.emb_entries e WHERE e.staging_id = s.staging_id)""", (SBX1,))}
        a, b = work_row(env.conn, "10.000", 0), work_row(env.conn, "20.000", 1)
        opened = env.svc.open_daily_emb_batches(date(2026, 12, 12))
        batch = [request_row(env.conn, r) for r in opened if request_row(env.conn, r)["project_id"] == SBX1]
        assert len(batch) == 1 and batch[0]["subject_ref"] == f"EMB-{SBX1}-20261212"
        assert set(batch[0]["payload"]["staging_ids"]) == {str(i) for i in before | {a, b}}
        assert env.svc.open_daily_emb_batches(date(2026, 12, 12)) == []                 # nothing is batched twice


# =========================================================================
# Idempotent resume (adversarial #8 for the approval path)
# =========================================================================
class TestIdempotentResume:
    def test_same_key_replays_the_stored_result_without_a_second_write(self, env):
        rid = open_po_gate(env, "PO-G-010", "30")
        k = key()
        first = env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", "ok", None, k)
        stamp = po_row(env.conn, "PO-G-010")["approved_at"]
        second = env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", "ok", None, k)
        assert (first["replayed"], second["replayed"], second["status"]) == (False, True, "APPROVED")
        assert po_row(env.conn, "PO-G-010")["approved_at"] == stamp
        assert env.conn.execute("SELECT count(*) FROM public.approval_decisions WHERE approval_request_id = %s",
                                (rid,)).fetchone()[0] == 1

    def test_same_key_with_a_different_decision_is_refused(self, env):
        rid = open_po_gate(env, "PO-G-011", "30")
        k = key()
        env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, k)
        with pytest.raises(Refused, match="different request"):
            env.svc.decide(rid, actor(env.conn, "BE-01"), "REJECT", None, None, k)

    def test_a_new_key_after_the_request_is_decided_is_a_conflict_and_changes_nothing(self, env):
        rid = open_po_gate(env, "PO-G-012", "30")
        env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())
        with pytest.raises(Conflict, match="already APPROVED"):
            env.svc.decide(rid, actor(env.conn, "ADM-01"), "REJECT", None, None, key())
        assert po_row(env.conn, "PO-G-012")["po_approval_status"] == "APPROVED"

    def test_a_replayed_refusal_is_replayed_too(self, env):
        inv = material_invoice(env.conn, "G-REPLAY", qty="220")
        rid = env.svc.request_gate("VENDOR_INVOICE", SBX1, str(inv.vendor_invoice_id), USER_IDS["BE-01"])
        k = key()
        for _ in range(2):
            with pytest.raises(Refused, match="resolution_note"):
                env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, k)
        assert env.conn.execute("SELECT count(*) FROM public.approval_decisions WHERE idempotency_key = %s",
                                (k,)).fetchone()[0] == 1

    def test_whatsapp_double_tap_is_a_single_transition(self, env):
        rid = open_po_gate(env, "PO-G-013", "30")
        sender = lookup_sender(env.conn, PHONE["BE-01"])
        services = SimpleNamespace(gates=env.svc)
        first = _handle_action(env.conn, sender, f"APV:{rid}", services, "wamid.TAP1")
        again = _handle_action(env.conn, sender, f"APV:{rid}", services, "wamid.TAP1")
        assert "approved" in first.replies[0].body and "approved" in again.replies[0].body
        assert env.conn.execute("SELECT count(*) FROM public.approval_decisions WHERE idempotency_key = 'wa:wamid.TAP1'"
                                ).fetchone()[0] == 1
        assert po_row(env.conn, "PO-G-013")["po_approval_status"] == "APPROVED"


# =========================================================================
# WhatsApp APV / RJV buttons
# =========================================================================
class TestWhatsAppResume:
    def test_buttons_respect_roles_and_limits(self, env):
        rid = open_po_gate(env, "PO-G-020", "120")                          # 600000.00: Director only
        services = SimpleNamespace(gates=env.svc)
        admin = lookup_sender(env.conn, PHONE["ADM-01"])
        with pytest.raises(UserError, match="Director approval needed"):
            _handle_action(env.conn, admin, f"APV:{rid}", services, "wamid.A1")
        site = lookup_sender(env.conn, PHONE["SE-01"])
        with pytest.raises(UserError):
            _handle_action(env.conn, site, f"APV:{rid}", services, "wamid.A2")
        director = lookup_sender(env.conn, PHONE["DIR-01"])
        out = _handle_action(env.conn, director, f"RJV:{rid}", services, "wamid.A3")
        assert "rejected" in out.replies[0].body
        assert po_row(env.conn, "PO-G-020")["po_approval_status"] == "REJECTED"

    def test_mismatch_cannot_be_approved_with_a_button(self, env):
        inv = material_invoice(env.conn, "G-WA", qty="220")
        rid = env.svc.request_gate("VENDOR_INVOICE", SBX1, str(inv.vendor_invoice_id), USER_IDS["BE-01"])
        with pytest.raises(UserError, match="resolution_note"):
            _handle_action(env.conn, lookup_sender(env.conn, PHONE["BE-01"]), f"APV:{rid}",
                           SimpleNamespace(gates=env.svc), "wamid.B1")

    def test_garbage_ids_and_missing_gate_service_are_polite_errors(self, env):
        sender = lookup_sender(env.conn, PHONE["BE-01"])
        with pytest.raises(UserError, match="not available"):
            _handle_action(env.conn, sender, f"APV:{uuid.uuid4()}", None, "wamid.C1")
        with pytest.raises(UserError):
            _handle_action(env.conn, sender, "APV:not-a-uuid", SimpleNamespace(gates=env.svc), "wamid.C2")
        with pytest.raises(UserError, match="not found"):
            _handle_action(env.conn, sender, f"APV:{uuid.uuid4()}", SimpleNamespace(gates=env.svc), "wamid.C3")


# =========================================================================
# Crash and restart (adversarial #10)
# =========================================================================
class TestCrashRecovery:
    def test_restart_with_a_fresh_pool_and_graph_resumes_the_paused_gate(self, env):
        rid = open_po_gate(env, "PO-G-030", "120")
        assert env.svc.graph.get_state(cfg(rid)).next == ("wait",)
        env.svc.close()                                                   # the process "dies": pool and graph are gone
        reborn = env.make()                                               # a brand new service, pool and graph
        assert reborn.graph.get_state(cfg(rid)).next == ("wait",)         # the pause survived in PostgreSQL
        reborn.decide(rid, actor(env.conn, "DIR-01"), "APPROVE", None, None, key())
        assert po_row(env.conn, "PO-G-030")["po_approval_status"] == "APPROVED"
        assert env.conn.execute("SELECT count(*) FROM public.approval_decisions WHERE approval_request_id = %s",
                                (rid,)).fetchone()[0] == 1
        assert reborn.graph.get_state(cfg(rid)).next == ()

    def test_restart_resumes_a_pending_ra_bill_without_duplicate_writes(self, env):
        bill = draft_ra_bill(env.conn, USER_IDS["BE-01"], SBX2, AS_OF)
        rid = env.svc.request_gate("RA_BILL", SBX2, bill.ra_bill_no, USER_IDS["BE-01"])
        env.svc.close()
        reborn = env.make()
        reborn.decide(rid, actor(env.conn, "DIR-01"), "APPROVE", None, None, key())
        assert env.conn.execute("SELECT count(*) FROM public.ra_bills WHERE project_id = %s AND ra_bill_no = %s",
                                (SBX2, bill.ra_bill_no)).fetchone()[0] == 1
        assert env.conn.execute("SELECT count(*) FROM public.ra_bill_lines WHERE project_id = %s AND ra_bill_no = %s",
                                (SBX2, bill.ra_bill_no)).fetchone()[0] == len(draft_lines(env.conn, SBX2, bill.ra_bill_no))

    def test_crash_after_the_ledger_write_but_before_the_checkpoint_does_not_write_twice(self, env):
        rid = open_po_gate(env, "PO-G-031", "30")
        payload = {"decision": "APPROVE", "user_id": str(USER_IDS["BE-01"]), "note": None, "overrides": {},
                   "idempotency_key": "k-crash"}
        env.svc._apply(rid, payload)                                      # the domain transaction committed ...
        stamp = po_row(env.conn, "PO-G-031")["approved_at"]
        assert env.svc.graph.get_state(cfg(rid)).next == ("wait",)        # ... but the graph never heard about it
        result = env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, "k-crash")
        assert result["status"] == "APPROVED"
        assert po_row(env.conn, "PO-G-031")["approved_at"] == stamp       # not approved a second time
        assert env.svc.graph.get_state(cfg(rid)).next == ()               # and the thread completed

    def test_an_unexpected_failure_in_apply_is_retried_with_the_new_decision(self, env):
        rid = open_po_gate(env, "PO-G-032", "30")
        real, calls = env.svc._apply, {"n": 0}

        def flaky(r, d):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("connection reset by peer")
            return real(r, d)
        env.svc._apply = flaky
        k = key()
        with pytest.raises(RuntimeError):
            env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, k)
        assert env.svc.graph.get_state(cfg(rid)).next == ("apply",)       # stopped exactly before apply
        assert po_row(env.conn, "PO-G-032")["po_approval_status"] == "PENDING_APPROVAL"
        retry = env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, k)   # client retries the same key
        assert retry["status"] == "APPROVED" and calls["n"] == 2
        assert env.conn.execute("SELECT count(*) FROM public.approval_decisions WHERE idempotency_key = %s",
                                (k,)).fetchone()[0] == 1

    def test_a_request_whose_graph_never_started_is_picked_up_by_maintenance(self, env):
        new_po(env.conn, "PO-G-033", "30")
        with env.conn.transaction():
            rid, created = env.svc.open_gate(env.conn, "PURCHASE_ORDER", SBX1, "PO-G-033", USER_IDS["BE-01"])
        assert created and env.svc.graph.checkpointer.get_tuple(cfg(rid)) is None     # crashed before launch()
        assert env.svc.resume_orphans() >= 1
        assert env.svc.graph.get_state(cfg(rid)).next == ("wait",)
        assert env.svc.resume_orphans() == 0                                          # idempotent
        env.svc.decide(rid, actor(env.conn, "BE-01"), "APPROVE", None, None, key())
        assert po_row(env.conn, "PO-G-033")["po_approval_status"] == "APPROVED"


def draft_lines(conn, project, number):
    return fetch_all(conn, "SELECT 1 FROM public.ra_bill_lines WHERE project_id = %s AND ra_bill_no = %s",
                     (project, number))


# =========================================================================
# Concurrency (committed rows, real connections)
# =========================================================================
class TestConcurrentDecisions:
    def test_two_simultaneous_decisions_produce_one_transition(self, seeded_db):
        connector = lambda: connect(seeded_db)                            # noqa: E731
        svc = GateService(connector, FakeWhatsApp(), open_checkpointer)
        rid = None
        try:
            with connector() as c:
                create_purchase_order(c, USER_IDS["BE-01"], SBX1, AS_OF, po_number="PO-G-CONC", vendor_id="V-004",
                                      lines=[PoLineInput("M-AAC", D("30"), D("5000.00"))])
                be, adm = load_actor(c, USER_IDS["BE-01"]), load_actor(c, USER_IDS["ADM-01"])
            rid = svc.request_gate("PURCHASE_ORDER", SBX1, "PO-G-CONC", USER_IDS["BE-01"])
            barrier, outcomes = threading.Barrier(2), []

            def go(who, k):
                barrier.wait()
                try:
                    outcomes.append(("ok", svc.decide(rid, who, "APPROVE", None, None, k)["status"]))
                except Conflict:
                    outcomes.append(("conflict", None))
            threads = [threading.Thread(target=go, args=(be, "conc-1")), threading.Thread(target=go, args=(adm, "conc-2"))]
            [t.start() for t in threads]
            [t.join() for t in threads]
            assert sorted(o[0] for o in outcomes) == ["conflict", "ok"]
            with connector() as c:
                assert c.execute("SELECT count(*) FROM public.approval_decisions WHERE approval_request_id = %s "
                                 "AND result_status = 'APPLIED'", (rid,)).fetchone()[0] == 1
                assert fetch_one(c, "SELECT po_approval_status FROM public.purchase_orders WHERE po_number = 'PO-G-CONC'"
                                 )["po_approval_status"] == "APPROVED"
        finally:
            svc.close()
            with connector() as c:
                if rid:
                    c.execute("DELETE FROM public.approval_decisions WHERE approval_request_id = %s", (rid,))
                    c.execute("DELETE FROM public.approval_requests WHERE approval_request_id = %s", (rid,))
                    for t in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                        c.execute(f"DELETE FROM langgraph.{t} WHERE thread_id = %s", (str(rid),))
                c.execute("DELETE FROM public.purchase_order_lines WHERE po_number = 'PO-G-CONC'")
                c.execute("DELETE FROM public.purchase_orders WHERE po_number = 'PO-G-CONC'")


# =========================================================================
# Scheduler (Day 7 / Day 28 cube reminders, eMB batches, upkeep)
# =========================================================================
class TestScheduler:
    def test_each_daily_job_runs_once_per_day_at_its_time(self, env):
        clock = {"now": datetime(2026, 12, 12, 8, 59, tzinfo=IST)}
        ctx = JobContext(shared(env.conn), env.wa, env.svc)
        sched = Scheduler(ctx, now=lambda: clock["now"])
        assert set(sched.tick()) == {"gate_maintenance"}                           # nothing daily is due yet
        clock["now"] = datetime(2026, 12, 12, 9, 0, tzinfo=IST)
        assert "cube_reminders" in sched.tick()
        clock["now"] = datetime(2026, 12, 12, 9, 30, tzinfo=IST)
        assert "cube_reminders" not in sched.tick()                                # not twice the same day
        clock["now"] = datetime(2026, 12, 12, 20, 0, tzinfo=IST)
        assert "emb_batches" in sched.tick()
        clock["now"] = datetime(2026, 12, 13, 9, 0, tzinfo=IST)
        assert "cube_reminders" in sched.tick()                                    # and again the next day

    def test_cube_reminders_are_sent_once_even_if_the_job_runs_twice(self, env):
        ctx = JobContext(shared(env.conn), env.wa, env.svc)
        today = date(2026, 12, 12)
        first = run_job(ctx, "cube_reminders", today)
        second = run_job(ctx, "cube_reminders", today)
        assert first >= 0 and second == 0
        assert len([s for s in env.wa.sent if s[0] == "text" and "cube test is due" in s[2]]) == first

    def test_a_job_is_skipped_while_another_worker_holds_its_lock(self, seeded_db):
        whatsapp = FakeWhatsApp()
        ctx = JobContext(lambda: connect(seeded_db), whatsapp, None)
        with connect(seeded_db) as other:
            other.execute("SELECT pg_advisory_lock(%s)", (JOB_LOCK_KEYS["cube_reminders"],))
            try:
                assert run_job(ctx, "cube_reminders", date(2026, 12, 12)) is None
                assert whatsapp.sent == []
            finally:
                other.execute("SELECT pg_advisory_unlock(%s)", (JOB_LOCK_KEYS["cube_reminders"],))
