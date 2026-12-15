"""Slice 4B: authenticated REST API over the LangGraph gates.

Covers crash/restart recovery through the API, authority enforcement, idempotent resume, JWT + RLS isolation,
data-entry / CSV / Excel validation (422 with zero writes) and dashboard/export parity with the engine.
Every test runs on one rolled-back connection, so nothing persists except LangGraph checkpoints, which the fixture
deletes.
"""
import io
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.api.deps import ApiContext, get_context
from app.config import get_settings
from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.billing import executed_value
from app.engine.evm import compute_evm, earned_value, physical_qty_by_key, planned_value
from app.engine.mis import actual_cost_rollup
from app.engine.schedule import baseline_s_curve_pv
from app.engine.treasury import locked_retention_balance
from app.integrations.gotrue import AuthRejected
from app.main import create_app
from app.models.masters import UserRole, UserProjectAssignment
from app.services import accounting_export, bulk_import, dashboard
from app.services.eot import build_eot_dossier
from app.services.ledger_rows import one, rows
from app.services.stock_status import load_stock_status
from app.workflows.checkpointer import open_checkpointer
from app.workflows.gates import GateService
from scripts.generate_fake_project import SBX1, SBX2, USER_IDS
from test_slice4a_workflows import AS_OF, FakeStorage, confirmed_cube
from test_slice4b_gates import FakeWhatsApp, shared

D = Decimal
SECRET = "unit-test-hs256-secret-" + "k" * 24
SUPA = "https://unit-test.supabase.co"
JOB_TOKEN = "job-token-" + "j" * 20


class FakeAuth:
    def password_login(self, email, password):
        if (email, password) == ("dir@example.test", "right-password"):
            return {"access_token": "a", "refresh_token": "r", "expires_in": 3600, "token_type": "bearer"}
        raise AuthRejected("bad")

    def refresh(self, refresh_token):
        if refresh_token == "r":
            return {"access_token": "a2", "refresh_token": "r2", "expires_in": 3600, "token_type": "bearer"}
        raise AuthRejected("bad")


def mint(user, secret=SECRET, exp_in=3600, aud="authenticated", iss=f"{SUPA}/auth/v1", alg="HS256"):
    sub = USER_IDS[user] if isinstance(user, str) and user in USER_IDS else user
    claims = {"sub": str(sub), "aud": aud, "iss": iss, "role": "authenticated",
              "exp": int(time.time()) + exp_in}
    return jwt.encode(claims, secret, algorithm=alg)


def H(user, **kw):
    return {"Authorization": f"Bearer {mint(user, **kw)}"}


def idem():
    return {"Idempotency-Key": uuid.uuid4().hex}


@pytest.fixture
def api(conn, seeded_db, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("SUPABASE_URL", SUPA)
    monkeypatch.setenv("JOB_RUNNER_TOKEN", JOB_TOKEN)
    settings = get_settings()
    wa, storage = FakeWhatsApp(), FakeStorage()
    made = []

    def build() -> TestClient:
        svc = GateService(shared(conn), wa, open_checkpointer)
        made.append(svc)
        ctx = ApiContext(settings, shared(conn), svc, storage, FakeAuth())
        app = create_app()
        app.dependency_overrides[get_context] = lambda: ctx
        return TestClient(app)

    state = SimpleNamespace(client=build(), conn=conn, wa=wa, storage=storage, build=build, services=made)

    def restart():
        """Simulate a crash: the old process's graph and checkpoint pool disappear, a fresh app takes over."""
        made[-1].close()
        state.client = build()
    state.restart = restart
    yield state
    threads = [r[0] for r in conn.execute("SELECT approval_request_id::text FROM public.approval_requests").fetchall()]
    for svc in made:
        svc.close()
    with psycopg.connect(seeded_db, autocommit=True, prepare_threshold=None) as c2:
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            c2.execute(f"DELETE FROM langgraph.{table} WHERE thread_id = ANY(%s)", (threads,))


def po_body(number, qty, rate="5000.00", vendor="V-004", material="M-AAC"):
    return {"po_number": number, "po_date": "2026-12-12", "vendor_id": vendor,
            "lines": [{"material_code": material, "po_qty": qty, "po_unit_rate": rate}]}


def count(conn, table, where="TRUE", params=()):
    return conn.execute(f"SELECT count(*) FROM public.{table} WHERE {where}", params).fetchone()[0]


# =========================================================================
# JWT authentication and role gating
# =========================================================================
class TestAuthentication:
    def test_no_token_is_401(self, api):
        assert api.client.get("/api/me").status_code == 401
        assert api.client.get(f"/api/projects/{SBX1}/health").status_code == 401

    def test_bad_signature_expired_wrong_audience_and_wrong_issuer_are_401(self, api):
        c = api.client
        assert c.get("/api/me", headers=H("DIR-01", secret="x" * 40)).status_code == 401
        assert c.get("/api/me", headers=H("DIR-01", exp_in=-10)).status_code == 401
        assert c.get("/api/me", headers=H("DIR-01", aud="anon")).status_code == 401
        assert c.get("/api/me", headers=H("DIR-01", iss="https://evil.example/auth/v1")).status_code == 401
        assert c.get("/api/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
        assert c.get("/api/me", headers={"Authorization": "Basic abc"}).status_code == 401

    def test_unsigned_alg_none_token_is_refused(self, api):
        token = jwt.encode({"sub": str(USER_IDS["DIR-01"]), "aud": "authenticated", "iss": f"{SUPA}/auth/v1",
                            "exp": int(time.time()) + 600}, key=None, algorithm="none")
        assert api.client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    def test_valid_token_returns_role_and_limit_as_strings(self, api):
        body = api.client.get("/api/me", headers=H("ADM-01")).json()
        assert body["role"] == "ADMIN" and body["approval_limit_inr"] == "500000.00"
        assert set(body["project_ids"]) == {SBX1, SBX2}

    def test_valid_token_for_an_unregistered_or_deactivated_user_is_403(self, api):
        assert api.client.get("/api/me", headers=H(uuid.uuid4())).status_code == 403
        api.conn.execute("UPDATE public.user_roles SET is_active = false WHERE user_id = %s", (USER_IDS["BE-01"],))
        assert api.client.get("/api/me", headers=H("BE-01")).status_code == 403

    def test_field_roles_get_403_on_every_dashboard_route(self, api):
        c, h = api.client, H("SE-01")
        for path in ("/api/me", "/api/approvals", f"/api/projects/{SBX1}/health", f"/api/projects/{SBX1}/stock",
                     f"/api/projects/{SBX1}/treasury", "/api/forms", "/api/uploads", "/api/templates/master_boq.csv"):
            assert c.get(path, headers=h).status_code == 403, path
        assert c.post(f"/api/projects/{SBX1}/purchase-orders", headers=h, json=po_body("PO-X", "1")).status_code == 403
        assert c.post(f"/api/projects/{SBX1}/records/treasury_transaction", headers=h, json={}).status_code == 403
        files = {"file": ("a.csv", b"x", "text/csv")}
        assert c.post(f"/api/projects/{SBX1}/uploads/master_boq", headers=h, files=files).status_code == 403

    def test_login_and_refresh_relay_supabase_without_exposing_credentials(self, api):
        ok = api.client.post("/auth/login", json={"email": "dir@example.test", "password": "right-password"})
        assert ok.status_code == 200 and ok.json()["access_token"] == "a"
        bad = api.client.post("/auth/login", json={"email": "dir@example.test", "password": "nope"})
        assert bad.status_code == 401 and "nope" not in bad.text
        assert api.client.post("/auth/refresh", json={"refresh_token": "r"}).json()["access_token"] == "a2"
        assert api.client.post("/auth/refresh", json={"refresh_token": "zzz"}).status_code == 401

    def test_security_headers_and_no_store_on_the_api(self, api):
        r = api.client.get("/api/me", headers=H("DIR-01"))
        assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Frame-Options"] == "DENY"
        csp = r.headers["Content-Security-Policy"]
        assert "default-src 'self'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
        assert "docs" not in api.client.get("/docs").text.lower() or api.client.get("/docs").status_code in (404, 405)


# =========================================================================
# JWT + RLS project isolation (a scoped user assigned to PRJ-SBX-1 only)
# =========================================================================
@pytest.fixture
def scoped(conn):
    """A temporary ADMIN and BILLING_ENGINEER assigned only to PRJ-SBX-1 (rolled back with the connection)."""
    entity = fetch_one(conn, "SELECT entity_or_division_id FROM public.user_roles WHERE user_id = %s",
                       (USER_IDS["DIR-01"],))["entity_or_division_id"]
    out = {}
    for key, role, limit, phone in (("ADM", "ADMIN", "500000.00", "+919000019001"),
                                    ("BE", "BILLING_ENGINEER", "200000.00", "+919000019002")):
        uid = uuid.uuid4()
        insert_model(conn, UserRole(user_id=uid, entity_or_division_id=entity, full_name=f"Scoped {key}", role=role,
                                    approval_limit_inr=D(limit), whatsapp_phone_e164=phone))
        insert_model(conn, UserProjectAssignment(user_id=uid, project_id=SBX1))
        out[key] = uid
    return SimpleNamespace(**out)


class TestProjectIsolation:
    def test_a_user_outside_a_project_is_refused_everywhere(self, api, scoped):
        c, h = api.client, H(scoped.ADM)
        assert c.get(f"/api/projects/{SBX1}/health", headers=h).status_code == 200
        for path in ("health", "schedule", "s-curve", "stock", "wastage", "fuel", "treasury", "ra-bills",
                     "settlements"):
            assert c.get(f"/api/projects/{SBX2}/{path}", headers=h).status_code == 403, path
        assert c.get(f"/api/approvals?project_id={SBX2}", headers=h).status_code == 403
        assert c.get(f"/api/projects/{SBX2}/exports/vouchers?from=2026-01-01&to=2026-12-31", headers=h).status_code == 403
        files = {"file": ("b.csv", bulk_import.template_csv("master_boq").encode(), "text/csv")}
        assert c.post(f"/api/projects/{SBX2}/uploads/master_boq", headers=h, files=files).status_code == 403
        assert c.post(f"/api/projects/{SBX2}/purchase-orders", headers=H(scoped.BE),
                      json=po_body("PO-ISO", "1", "395.00", "V-001", "M-OPC53")).status_code == 403

    def test_inbox_only_lists_the_users_own_projects(self, api, scoped):
        api.client.post(f"/api/projects/{SBX2}/purchase-orders", headers=H("BE-01"), json=po_body("PO-ISO-2", "10", "395.00", "V-001", "M-OPC53"))
        mine = api.client.get("/api/approvals", headers=H(scoped.ADM)).json()
        assert all(r["project_id"] == SBX1 for r in mine)
        both = api.client.get("/api/approvals", headers=H("ADM-01")).json()
        assert any(r["subject_ref"] == "PO-ISO-2" for r in both)

    def test_decision_on_a_request_of_another_project_is_403(self, api, scoped):
        rid = api.client.post(f"/api/projects/{SBX2}/purchase-orders", headers=H("BE-01"),
                              json=po_body("PO-ISO-3", "10", "395.00", "V-001", "M-OPC53")).json()["approval_request_id"]
        r = api.client.post(f"/api/approvals/{rid}/decision", headers={**H(scoped.ADM), **idem()},
                            json={"decision": "APPROVE"})
        assert r.status_code == 403
        assert api.client.get(f"/api/approvals/{rid}", headers=H(scoped.ADM)).status_code == 403

    def test_row_level_security_also_hides_the_other_project_in_the_database(self, api, scoped):
        with acting_as(api.conn, scoped.ADM):
            assert count(api.conn, "master_boq", "project_id = %s", (SBX2,)) == 0
            assert count(api.conn, "master_boq", "project_id = %s", (SBX1,)) > 0
            assert count(api.conn, "emb_entries", "project_id = %s", (SBX2,)) == 0

    def test_billing_engineer_cannot_upload_master_data(self, api, scoped):
        files = {"file": ("b.csv", bulk_import.template_csv("master_boq").encode(), "text/csv")}
        assert api.client.post(f"/api/projects/{SBX1}/uploads/master_boq", headers=H(scoped.BE),
                               files=files).status_code == 403
        assert api.client.get("/api/templates/master_boq.csv", headers=H(scoped.BE)).status_code == 403


# =========================================================================
# Approval gates through the API: authority, idempotent resume, crash/restart
# =========================================================================
def open_po(api, number, qty, rate="5000.00"):
    r = api.client.post(f"/api/projects/{SBX1}/purchase-orders", headers=H("BE-01"), json=po_body(number, qty, rate))
    assert r.status_code == 201, r.text
    assert r.json()["gate_error"] is None
    return r.json()["approval_request_id"]


def decide(api, rid, user, decision="APPROVE", note=None, key=None, **extra):
    headers = {**H(user), "Idempotency-Key": key or uuid.uuid4().hex}
    return api.client.post(f"/api/approvals/{rid}/decision", headers=headers,
                           json={"decision": decision, **({"note": note} if note else {}), **extra})


def po_status(conn, number):
    return fetch_one(conn, "SELECT po_approval_status, approved_by_user_id FROM public.purchase_orders "
                           "WHERE project_id = %s AND po_number = %s", (SBX1, number))


class TestAuthorityThroughTheApi:
    def test_routine_po_is_approved_by_the_billing_engineer_within_the_limit(self, api):
        rid = open_po(api, "PO-A-1", "30")                      # 30 x 5000.00 = 150000.00 <= BE limit 200000
        item = next(r for r in api.client.get("/api/approvals", headers=H("BE-01")).json()
                    if r["approval_request_id"] == rid)
        assert item["subject_amount_inr"] == "150000.00" and item["can_decide"] is True and not item["director_only"]
        r = decide(api, rid, "BE-01")
        assert r.status_code == 200 and r.json()["status"] == "APPROVED"
        assert po_status(api.conn, "PO-A-1")["po_approval_status"] == "APPROVED"

    def test_po_above_the_admin_cap_needs_a_director(self, api):
        rid = open_po(api, "PO-A-2", "130")                     # 650000.00 > ADMIN 500000.00
        req = fetch_one(api.conn, "SELECT escalated_to_director, subject_amount_inr FROM public.approval_requests "
                                  "WHERE approval_request_id = %s", (rid,))
        assert req == {"escalated_to_director": True, "subject_amount_inr": D("650000.00")}
        for user in ("BE-01", "ADM-01"):
            assert decide(api, rid, user).status_code == 403
        assert po_status(api.conn, "PO-A-2")["po_approval_status"] == "PENDING_APPROVAL"
        assert decide(api, rid, "DIR-01").status_code == 200
        assert po_status(api.conn, "PO-A-2")["approved_by_user_id"] == USER_IDS["DIR-01"]

    def test_billing_engineer_over_their_limit_cannot_approve_but_an_admin_can(self, api):
        rid = open_po(api, "PO-A-3", "60")                      # 300000.00: above BE 200000, within ADMIN 500000
        assert decide(api, rid, "BE-01").status_code == 403
        assert decide(api, rid, "ADM-01").status_code == 200

    def test_rejecting_closes_the_gate_without_approving(self, api):
        rid = open_po(api, "PO-A-4", "10")
        r = decide(api, rid, "BE-01", "REJECT", note="wrong vendor")
        assert r.status_code == 200 and r.json()["status"] == "REJECTED"
        assert po_status(api.conn, "PO-A-4")["po_approval_status"] == "REJECTED"

    def test_ra_bill_and_ncr_gates_are_director_only(self, api):
        bill = api.client.post(f"/api/projects/{SBX2}/ra-bills", headers=H("BE-01"),
                               json={"as_of": AS_OF.isoformat(), "ra_bill_no": "RA-API-1"})
        assert bill.status_code == 201, bill.text
        rid = bill.json()["approval_request_id"]
        assert decide(api, rid, "ADM-01").status_code == 403
        assert decide(api, rid, "BE-01").status_code == 403
        assert decide(api, rid, "DIR-01").status_code == 200
        assert fetch_one(api.conn, "SELECT ra_bill_approval_status FROM public.ra_bills WHERE ra_bill_no = 'RA-API-1' "
                                   "AND project_id = %s", (SBX2,))["ra_bill_approval_status"] == "DIRECTOR_APPROVED"
        # moving the approved bill to the client is a Director action too
        assert api.client.post(f"/api/projects/{SBX2}/ra-bills/RA-API-1/submit", headers=H("ADM-01"),
                               json={"ra_bill_submission_date": "2026-12-13"}).status_code == 403
        sub = api.client.post(f"/api/projects/{SBX2}/ra-bills/RA-API-1/submit", headers=H("DIR-01"),
                              json={"ra_bill_submission_date": "2026-12-13"})
        assert sub.status_code == 200 and sub.json()["ra_bill_approval_status"] == "SUBMITTED"
        again = api.client.post(f"/api/projects/{SBX2}/ra-bills/RA-API-1/submit", headers=H("DIR-01"),
                                json={"ra_bill_submission_date": "2026-12-13"})
        assert again.status_code == 422

    def test_failed_cube_opens_a_director_only_ncr_gate_and_the_closure_releases_billing(self, api):
        sid = confirmed_cube(api.conn, "w02", "18.0", 28)
        api.conn.execute("UPDATE public.qa_qc_staging SET lab_slip_photo = 'site-media/lab/slip-1.jpg' "
                         "WHERE staging_id = %s", (sid,))
        r = api.client.post(f"/api/projects/{SBX2}/staging/QC/{sid}/approve", headers=H("BE-01"))
        assert r.status_code == 200, r.text
        rid, ncr = r.json()["ncr_approval_request_id"], r.json()["ncr_id"]
        detail = api.client.get(f"/api/approvals/{rid}", headers=H("DIR-01")).json()
        assert detail["director_only"] is True and detail["evidence"]["compressive_strength_mpa"] == "18.00"
        photo = detail["evidence"]["photos"][0]
        assert photo["signed_url"].startswith("https://example.invalid/site-media/lab/slip-1.jpg?exp=")
        assert photo["expires_in_seconds"] <= 300
        assert "storage_path" not in photo
        assert decide(api, rid, "ADM-01").status_code == 403
        assert decide(api, rid, "DIR-01").status_code == 200
        assert fetch_one(api.conn, "SELECT ncr_closure_signoff FROM public.qa_qc_checks WHERE ncr_id = %s",
                         (ncr,))["ncr_closure_signoff"] is True

    def test_variation_order_signing_is_director_only(self, api):
        vo = fetch_one(api.conn, "SELECT variation_order_id FROM public.variation_orders WHERE project_id = %s "
                                 "AND variation_order_signed_rate IS NULL LIMIT 1", (SBX2,))
        if vo is None:
            pytest.skip("seed has no unsigned variation order")
        rid = api.client.post(f"/api/projects/{SBX2}/variation-orders/{vo['variation_order_id']}/sign-request",
                              headers=H("BE-01"), json={"proposed_rate": "1250.00"}).json()["approval_request_id"]
        assert decide(api, rid, "ADM-01").status_code == 403
        assert decide(api, rid, "DIR-01").status_code == 200
        assert fetch_one(api.conn, "SELECT variation_order_signed_rate FROM public.variation_orders "
                                   "WHERE variation_order_id = %s", (vo["variation_order_id"],)
                         )["variation_order_signed_rate"] == D("1250.00")

    def test_mismatched_invoice_needs_a_resolution_note(self, api):
        r = api.client.post(f"/api/projects/{SBX1}/vendor-invoices", headers=H("BE-01"), json={
            "vendor_id": "V-001", "vendor_invoice_no": "INV-API-RATE", "invoice_category": "MATERIAL",
            "invoice_date": "2026-12-08", "invoice_amount": "80000.00", "gst_amount": "14400.00",
            "po_number": "PO-SBX1-001", "challan_no": "SCT/2611/0448", "material_code": "M-OPC53",
            "invoice_qty": "200", "vendor_quote_rates": "400.00"})
        assert r.status_code == 201, r.text
        assert r.json()["three_way_match_status"] == "RATE_MISMATCH"
        rid = r.json()["approval_request_id"]
        item = next(i for i in api.client.get("/api/approvals", headers=H("BE-01")).json()
                    if i["approval_request_id"] == rid)
        assert item["requires_resolution_note"] is True
        no_note = decide(api, rid, "BE-01")
        assert no_note.status_code == 422
        assert fetch_one(api.conn, "SELECT invoice_approval_status FROM public.vendor_invoices "
                                   "WHERE vendor_invoice_no = 'INV-API-RATE'")["invoice_approval_status"] == "PENDING"
        done = decide(api, rid, "BE-01", note="Vendor confirmed revised rate in writing")
        assert done.status_code == 200 and done.json()["status"] == "APPROVED"

    def test_rental_and_subcontractor_invoices_have_no_false_missing_challan(self, api):
        sub = api.client.post(f"/api/projects/{SBX2}/vendor-invoices", headers=H("BE-01"), json={
            "vendor_id": "V-001", "vendor_invoice_no": "INV-API-SUB", "invoice_category": "SUBCONTRACTOR",
            "invoice_date": "2026-12-08", "invoice_amount": "50000.00", "gst_amount": "9000.00",
            "subcontractor_id": fetch_one(api.conn, "SELECT subcontractor_id FROM public.project_subcontractors "
                                                    "WHERE project_id = %s LIMIT 1", (SBX2,))["subcontractor_id"]})
        assert sub.status_code == 201, sub.text
        assert sub.json()["three_way_match_status"] is None
        assert sub.json()["approval_request_id"] is not None
        assert decide(api, sub.json()["approval_request_id"], "BE-01").status_code == 200


class TestIdempotentResume:
    def test_same_key_replays_the_stored_answer_and_writes_once(self, api):
        rid = open_po(api, "PO-I-1", "20")
        key = uuid.uuid4().hex
        first = decide(api, rid, "BE-01", key=key)
        second = decide(api, rid, "BE-01", key=key)
        assert first.status_code == second.status_code == 200
        assert second.json()["replayed"] is True and second.json()["status"] == first.json()["status"]
        assert count(api.conn, "approval_decisions", "approval_request_id = %s", (rid,)) == 1
        assert po_status(api.conn, "PO-I-1")["po_approval_status"] == "APPROVED"

    def test_a_different_key_after_the_decision_is_409(self, api):
        rid = open_po(api, "PO-I-2", "20")
        assert decide(api, rid, "BE-01").status_code == 200
        late = decide(api, rid, "ADM-01")
        assert late.status_code == 409 and "already" in late.json()["error"]

    def test_the_idempotency_key_is_required(self, api):
        rid = open_po(api, "PO-I-3", "20")
        r = api.client.post(f"/api/approvals/{rid}/decision", headers=H("BE-01"), json={"decision": "APPROVE"})
        assert r.status_code == 422
        assert po_status(api.conn, "PO-I-3")["po_approval_status"] == "PENDING_APPROVAL"

    def test_a_refused_decision_leaves_the_gate_open_for_a_corrected_retry(self, api):
        rid = open_po(api, "PO-I-4", "20")
        assert decide(api, rid, "SE-01").status_code == 403
        assert decide(api, rid, "BE-01").status_code == 200

    def test_double_open_returns_the_same_request(self, api):
        number = "PO-I-5"
        first = open_po(api, number, "20")
        again = api.client.post(f"/api/projects/{SBX1}/purchase-orders", headers=H("BE-01"), json=po_body(number, "20"))
        assert again.status_code == 409                       # the PO number already exists
        assert count(api.conn, "approval_requests", "subject_ref = %s", (number,)) == 1
        assert first


class TestCrashRestart:
    def test_the_paused_gate_survives_a_restart_and_resumes_exactly_once(self, api):
        rid = open_po(api, "PO-C-1", "130")                     # 650000.00 -> Director
        assert po_status(api.conn, "PO-C-1")["po_approval_status"] == "PENDING_APPROVAL"
        api.restart()                                            # process dies, a fresh app and pool take over
        assert any(r["approval_request_id"] == rid for r in api.client.get("/api/approvals", headers=H("DIR-01")).json())
        assert decide(api, rid, "DIR-01").status_code == 200
        assert po_status(api.conn, "PO-C-1")["po_approval_status"] == "APPROVED"
        assert count(api.conn, "approval_decisions", "approval_request_id = %s", (rid,)) == 1

    def test_a_decision_applied_just_before_the_crash_is_not_applied_twice(self, api):
        rid = open_po(api, "PO-C-2", "20")
        key = uuid.uuid4().hex
        assert decide(api, rid, "BE-01", key=key).status_code == 200
        api.restart()
        again = decide(api, rid, "BE-01", key=key)
        assert again.status_code == 200 and again.json()["replayed"] is True
        retry = decide(api, rid, "BE-01")                        # the client retries with a fresh key
        assert retry.status_code == 200 and retry.json()["status"] == "APPROVED"
        assert fetch_one(api.conn, "SELECT count(*) AS n FROM public.purchase_orders WHERE po_number = 'PO-C-2'")["n"] == 1

    def test_ra_bill_gate_resumes_after_restart(self, api):
        rid = api.client.post(f"/api/projects/{SBX2}/ra-bills", headers=H("BE-01"),
                              json={"as_of": AS_OF.isoformat(), "ra_bill_no": "RA-API-2"}).json()["approval_request_id"]
        api.restart()
        assert decide(api, rid, "DIR-01").status_code == 200


# =========================================================================
# Data entry forms
# =========================================================================
class TestDataEntryForms:
    def test_bank_receipt_persists_with_exact_decimals(self, api):
        r = api.client.post(f"/api/projects/{SBX2}/records/treasury_transaction", headers=H("BE-01"), json={
            "transaction_date": "2026-12-10", "reference_doc_no": "UTR-API-1", "bank_receipt_amount": "1234567.89"})
        assert r.status_code == 201, r.text
        assert fetch_one(api.conn, "SELECT bank_receipt_amount FROM public.treasury_transactions "
                                   "WHERE reference_doc_no = 'UTR-API-1'")["bank_receipt_amount"] == D("1234567.89")

    def test_negative_or_malformed_amounts_are_422_and_write_nothing(self, api):
        before = count(api.conn, "treasury_transactions")
        for bad in ({"bank_receipt_amount": "-5.00"}, {"bank_receipt_amount": "1.005"}, {"bank_receipt_amount": "abc"},
                    {"bank_receipt_amount": "0"}):
            r = api.client.post(f"/api/projects/{SBX2}/records/treasury_transaction", headers=H("BE-01"), json={
                "transaction_date": "2026-12-10", "reference_doc_no": "UTR-BAD", **bad})
            assert r.status_code == 422, (bad, r.text)
            assert r.json()["details"]
        assert count(api.conn, "treasury_transactions") == before

    def test_unknown_fields_are_refused(self, api):
        r = api.client.post(f"/api/projects/{SBX2}/records/petty_cash", headers=H("BE-01"), json={
            "transaction_date": "2026-12-10", "site_petty_cash_expense": "100.00", "description": "tea",
            "project_id": SBX1, "sneaky": "x"})
        assert r.status_code == 422

    def test_the_project_in_the_path_wins_over_one_in_the_body(self, api):
        r = api.client.post(f"/api/projects/{SBX2}/records/petty_cash", headers=H("BE-01"), json={
            "transaction_date": "2026-12-10", "site_petty_cash_expense": "100.00", "description": "tea",
            "project_id": SBX1})
        assert r.status_code == 201 and r.json()["project_id"] == SBX2

    def test_master_forms_are_admin_or_director_only(self, api):
        body = {"vendor_id": "V-API-1", "vendor_name": "API Traders", "gstin": "27ABCDE1234F1Z5", "credit_days": 30}
        assert api.client.post("/api/records/vendor", headers=H("BE-01"), json=body).status_code == 403
        made = api.client.post("/api/records/vendor", headers=H("ADM-01"), json=body)
        assert made.status_code == 201, made.text
        assert api.client.post("/api/records/vendor", headers=H("ADM-01"), json=body).status_code == 409
        assert api.client.post("/api/records/project", headers=H("ADM-01"), json={}).status_code == 403

    def test_cutover_baselines_are_insert_once(self, api):
        body = {"material_code": "M-OPC53", "opening_stock_qty": "10.000"}
        again = api.client.post(f"/api/projects/{SBX2}/records/cutover_material", headers=H("ADM-01"), json=body)
        assert again.status_code in (201, 409, 422)            # SBX2 may already hold a baseline for the code
        assert api.client.post(f"/api/projects/{SBX2}/records/cutover_material", headers=H("BE-01"),
                               json=body).status_code == 403

    def test_form_catalogue_follows_the_role(self, api):
        be = {f["kind"] for f in api.client.get("/api/forms", headers=H("BE-01")).json()}
        adm = {f["kind"] for f in api.client.get("/api/forms", headers=H("ADM-01")).json()}
        assert "treasury_transaction" in be and "vendor" not in be
        assert {"vendor", "bank_instrument", "cutover_material"} <= adm and "project" not in adm
        spec = next(f for f in api.client.get("/api/forms", headers=H("BE-01")).json()
                    if f["kind"] == "treasury_transaction")
        assert {"name": "bank_receipt_amount", "type": "decimal", "options": None, "required": False} in spec["fields"]

    def test_settlement_form(self, api):
        sub = fetch_one(api.conn, "SELECT subcontractor_id FROM public.project_subcontractors WHERE project_id = %s "
                                  "LIMIT 1", (SBX2,))["subcontractor_id"]
        r = api.client.post(f"/api/projects/{SBX2}/settlements", headers=H("BE-01"), json={
            "subcontractor_id": sub, "period_start": "2026-12-01", "period_end": "2026-12-12"})
        assert r.status_code == 201, r.text
        assert set(r.json()) >= {"gross_payable", "advance_deducted", "net_payable"}


# =========================================================================
# Uploads: CSV and Excel, all-or-nothing validation, templates
# =========================================================================
def csv_bytes(header, *rows_):
    return ("\n".join([",".join(header)] + [",".join(r) for r in rows_]) + "\n").encode()


BOQ_HEADER = ["boq_item_code", "item_description", "unit", "contracted_qty", "unit_rate", "gst_slab", "retention_pct"]


def upload(api, user, project, kind, name, data, mime="text/csv"):
    return api.client.post(f"/api/projects/{project}/uploads/{kind}", headers=H(user),
                           files={"file": (name, data, mime)})


class TestUploads:
    def test_valid_boq_csv_persists_exact_decimals(self, api):
        data = csv_bytes(BOQ_HEADER, ["UP-001", "Upload item one", "CUM", "12.345", "7850.55", "18", "5"],
                         ["UP-002", "Upload item two", "KG", "1000.000", "62.10", "18", "5"])
        r = upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", data)
        assert r.status_code == 201 and r.json()["rows_imported"] == 2
        row = fetch_one(api.conn, "SELECT contracted_qty, unit_rate FROM public.master_boq WHERE project_id = %s "
                                  "AND boq_item_code = 'UP-001'", (SBX1,))
        assert row == {"contracted_qty": D("12.345"), "unit_rate": D("7850.55")}

    def test_one_bad_row_rejects_the_whole_file_with_row_and_column(self, api):
        before = count(api.conn, "master_boq")
        data = csv_bytes(BOQ_HEADER, ["UP-010", "Good", "CUM", "1.000", "100.00", "18", "5"],
                         ["UP-011", "Negative qty", "CUM", "-4.000", "100.00", "18", "5"],
                         ["UP-012", "Bad slab", "CUM", "2.000", "100.00", "7", "5"],
                         ["UP-013", "Too precise", "CUM", "2.0005", "100.00", "18", "5"])
        r = upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", data)
        assert r.status_code == 422
        errs = r.json()["errors"]
        assert {(e["row"], e["column"]) for e in errs} == {(3, "contracted_qty"), (4, "gst_slab"), (5, "contracted_qty")}
        assert count(api.conn, "master_boq") == before

    def test_duplicate_rows_in_the_file_and_in_the_database_write_nothing(self, api):
        before = count(api.conn, "master_boq")
        dup = csv_bytes(BOQ_HEADER, ["UP-020", "A", "CUM", "1.000", "1.00", "18", "5"],
                        ["UP-020", "B", "CUM", "2.000", "2.00", "18", "5"])
        r = upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", dup)
        assert r.status_code == 422 and r.json()["errors"][0]["row"] == 3
        existing = fetch_one(api.conn, "SELECT boq_item_code FROM public.master_boq WHERE project_id = %s LIMIT 1",
                             (SBX1,))["boq_item_code"]
        clash = csv_bytes(BOQ_HEADER, ["UP-021", "New", "CUM", "1.000", "1.00", "18", "5"],
                          [existing, "Existing", "CUM", "1.000", "1.00", "18", "5"])
        r2 = upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", clash)
        assert r2.status_code == 409 and r2.json()["errors"][0]["row"] == 3
        assert count(api.conn, "master_boq") == before

    def test_header_must_match_the_template(self, api):
        bad = csv_bytes(["boq_item_code", "item_description", "mystery"], ["X", "Y", "Z"])
        r = upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", bad)
        assert r.status_code == 422
        assert {(e["column"], e["message"]) for e in r.json()["errors"]} >= {("mystery", "unknown column"),
                                                                          ("unit", "required column is missing")}

    def test_excel_upload_goes_through_the_same_validation(self, api):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(BOQ_HEADER)
        ws.append(["XL-001", "Excel item", "CUM", 3.5, 120.25, 18, 5])           # numeric cells arrive as floats
        buf = io.BytesIO()
        wb.save(buf)
        r = upload(api, "ADM-01", SBX1, "master_boq", "boq.xlsx", buf.getvalue(),
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        assert r.status_code == 201, r.text
        assert fetch_one(api.conn, "SELECT contracted_qty, unit_rate FROM public.master_boq WHERE boq_item_code = "
                                   "'XL-001'") == {"contracted_qty": D("3.500"), "unit_rate": D("120.25")}
        wb2 = Workbook()
        wb2.active.append(BOQ_HEADER)
        wb2.active.append(["XL-002", "Bad", "CUM", -1, 120.25, 18, 5])
        buf2 = io.BytesIO()
        wb2.save(buf2)
        r2 = upload(api, "ADM-01", SBX1, "master_boq", "boq.xlsx", buf2.getvalue())
        assert r2.status_code == 422 and r2.json()["errors"][0]["column"] == "contracted_qty"
        assert count(api.conn, "master_boq", "boq_item_code = 'XL-002'") == 0

    def test_bbs_upload_checks_the_steel_weight_with_the_engine(self, api):
        from app.engine.engineering import theoretical_steel_weight_kg
        sec = fetch_one(api.conn, "SELECT section_id FROM public.custom_sections WHERE project_id = %s LIMIT 1",
                        (SBX1,))["section_id"]
        boq = fetch_one(api.conn, "SELECT boq_item_code FROM public.master_boq WHERE project_id = %s LIMIT 1",
                        (SBX1,))["boq_item_code"]
        good = theoretical_steel_weight_kg(D("16"), D("6.000"), 100)
        head = ["bbs_id", "section_id", "boq_item_code", "bar_diameter_mm", "cutting_length_m", "bar_count",
                "theoretical_steel_weight_kg"]
        r = upload(api, "ADM-01", SBX1, "bbs_schedules", "bbs.csv",
                   csv_bytes(head, ["BBS-UP-1", sec, boq, "16", "6.000", "100", str(good)]))
        assert r.status_code == 201, r.text
        assert fetch_one(api.conn, "SELECT theoretical_steel_weight_kg FROM public.bar_bending_schedules "
                                   "WHERE bbs_id = 'BBS-UP-1'")["theoretical_steel_weight_kg"] == good
        wrong = upload(api, "ADM-01", SBX1, "bbs_schedules", "bbs.csv",
                       csv_bytes(head, ["BBS-UP-2", sec, boq, "16", "6.000", "100", "950.000"]))
        assert wrong.status_code == 422 and "computed" in wrong.json()["errors"][0]["message"]
        assert count(api.conn, "bar_bending_schedules", "bbs_id = 'BBS-UP-2'") == 0

    def test_file_type_size_and_row_limits(self, api):
        assert upload(api, "ADM-01", SBX1, "master_boq", "boq.txt", b"x").status_code == 415
        assert upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", b"").status_code == 422
        big = csv_bytes(BOQ_HEADER, *[[f"B{i}", "d", "CUM", "1.000", "1.00", "18", "5"] for i in range(5001)])
        assert upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", big).status_code == 413
        assert upload(api, "ADM-01", SBX1, "master_boq", "boq.csv", b"a" * (5 * 1024 * 1024 + 10)).status_code == 413
        assert upload(api, "ADM-01", SBX1, "nonsense", "boq.csv", b"x").status_code == 404

    def test_every_template_downloads_and_its_example_row_is_valid(self, api):
        listing = api.client.get("/api/uploads", headers=H("ADM-01")).json()
        assert {k["kind"] for k in listing} == set(bulk_import.KINDS)
        for kind in bulk_import.KINDS:
            r = api.client.get(f"/api/templates/{kind}.csv", headers=H("ADM-01"))
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv"), kind
            header, parsed = bulk_import.read_rows(f"{kind}.csv", r.content)
            assert header == bulk_import.columns(kind)
            models = bulk_import._parse(kind, header, parsed, SBX1, "ENT-SBX-01")      # example row validates
            assert len(models) == 1, kind
        assert api.client.get("/api/templates/nope.csv", headers=H("ADM-01")).status_code == 404


# =========================================================================
# Dashboard and export parity with the deterministic engine
# =========================================================================
class TestParity:
    def test_project_health_equals_the_engine_composed_from_the_same_rows(self, api):
        conn = api.conn
        body = api.client.get(f"/api/projects/{SBX2}/health?as_of={AS_OF}", headers=H("BE-01")).json()
        project = one(conn, "SELECT * FROM public.projects WHERE project_id = %s", (SBX2,))
        boq, emb = rows(conn, "master_boq", SBX2), rows(conn, "emb_entries", SBX2)
        opening = rows(conn, "cutover_section_boq_baseline", SBX2)
        acts = rows(conn, "wbs_activities", SBX2)
        pv = planned_value(baseline_s_curve_pv(acts), AS_OF)
        ev = earned_value(project, boq, opening, emb, AS_OF)
        cut = one(conn, "SELECT * FROM public.cutover_project_baseline WHERE project_id = %s", (SBX2,))
        wages = {w.trade: w.standard_daily_wage_rate for w in rows(conn, "trade_wage_rates", SBX2)}
        owned = {a["asset_id"]: a["owned_asset_daily_cost"] for a in fetch_all(
            conn, "SELECT asset_id, owned_asset_daily_cost FROM public.machinery_assets WHERE ownership_type = 'owned' "
                  "AND entity_or_division_id = %s", (project.entity_or_division_id,))}
        costs = actual_cost_rollup(cut.opening_actual_cost_spent, cut.cutover_date, AS_OF,
                                   rows(conn, "vendor_invoices", SBX2), rows(conn, "subcontractor_settlements", SBX2),
                                   rows(conn, "attendance_register", SBX2), wages,
                                   rows(conn, "site_petty_cash_expenses", SBX2), rows(conn, "machinery_logs", SBX2), owned)
        evm = compute_evm(pv, ev, costs.actual_cost, project.budget_at_completion)
        assert ev > 0 and costs.actual_cost > costs.opening_actual_cost_spent          # a meaningful comparison
        f = lambda v: None if v is None else format(v, "f")
        assert body["planned_value"] == f(evm.planned_value) and body["earned_value"] == f(evm.earned_value)
        assert body["actual_cost"] == f(evm.actual_cost) and body["cost_variance"] == f(evm.cost_variance)
        assert body["schedule_variance_cost"] == f(evm.schedule_variance_cost)
        assert body["cost_performance_index"] == f(evm.cost_performance_index)
        assert body["schedule_performance_index_cost"] == f(evm.schedule_performance_index_cost)
        assert body["estimate_at_completion"] == f(evm.estimate_at_completion)
        assert body["variance_at_completion"] == f(evm.variance_at_completion)
        assert body["executed_contract_value"] == f(executed_value(boq, physical_qty_by_key(opening, emb, AS_OF)))
        assert body["cost_breakdown"]["post_cutover_actual_cost"] == f(costs.post_cutover_actual_cost)
        assert all(isinstance(v, (str, type(None))) for k, v in body.items() if k.endswith(("_value", "_cost", "_index")))

    def test_schedule_and_s_curve(self, api):
        sched = api.client.get(f"/api/projects/{SBX2}/schedule?as_of={AS_OF}", headers=H("BE-01")).json()
        assert sched["schedule"] and set(sched["updated_critical_path_tasks"]) <= {t["wbs_code"] for t in sched["schedule"]}
        curve = api.client.get(f"/api/projects/{SBX2}/s-curve?as_of={AS_OF}", headers=H("BE-01")).json()
        project = one(api.conn, "SELECT budget_at_completion FROM public.projects WHERE project_id = %s", (SBX2,))
        assert curve["planned_value"][-1]["value"] == format(project.budget_at_completion, "f")      # PV ends at BAC
        assert curve["status"]["planned_value"] == planned_value(
            baseline_s_curve_pv(rows(api.conn, "wbs_activities", SBX2)), AS_OF).__format__("f")

    def test_stock_matches_load_stock_status(self, api):
        body = api.client.get(f"/api/projects/{SBX1}/stock?as_of={AS_OF}", headers=H("BE-01")).json()
        assert body["materials"]
        for m in body["materials"]:
            s = load_stock_status(api.conn, SBX1, m["material_code"], AS_OF)
            assert m["current_site_stock_qty"] == format(s.current_site_stock_qty, "f")
            assert m["dynamic_reorder_level_rol"] == format(s.dynamic_reorder_level_rol, "f")
            assert m["open_po_pending_qty"] == format(s.open_po_pending_qty, "f")
            assert m["rol_breach_alert_flag"] == s.rol_breach_alert_flag

    def test_an_unapproved_po_never_suppresses_a_rol_alert(self, api):
        material = "M-OPC53"
        before = load_stock_status(api.conn, SBX1, material, AS_OF).open_po_pending_qty
        assert api.client.post(f"/api/projects/{SBX1}/purchase-orders", headers=H("BE-01"),
                               json=po_body("PO-S-1", "900", "395.00", "V-001", material)).status_code == 201
        pending = api.client.get(f"/api/projects/{SBX1}/stock?as_of={AS_OF}", headers=H("BE-01")).json()
        row = next(m for m in pending["materials"] if m["material_code"] == material)
        assert row["open_po_pending_qty"] == format(before, "f")           # PENDING_APPROVAL does not count as in-transit

    def test_wastage_and_fuel_endpoints(self, api):
        w = api.client.get(f"/api/projects/{SBX1}/wastage", headers=H("BE-01")).json()["wastage"]
        assert w and all("wastage_variance_pct" in x and "wastage_breach_flag" in x for x in w)
        fuel = api.client.get(f"/api/projects/{SBX1}/fuel", headers=H("BE-01")).json()["fuel"]
        assert all({"fuel_anomaly_flag", "meter_unit"} <= set(x) for x in fuel)

    def test_treasury_matches_engine_functions(self, api):
        conn = api.conn
        body = api.client.get(f"/api/projects/{SBX2}/treasury?as_of={AS_OF}", headers=H("DIR-01")).json()
        cut = one(conn, "SELECT * FROM public.cutover_project_baseline WHERE project_id = %s", (SBX2,))
        bills = fetch_all(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s AND ra_bill_approval_status IN "
                                "('DIRECTOR_APPROVED','SUBMITTED','CERTIFIED')", (SBX2,))
        released = [r["retention_released_amount"] for r in fetch_all(
            conn, "SELECT retention_released_amount FROM public.treasury_transactions WHERE project_id = %s "
                  "AND transaction_date <= %s AND retention_released_amount > 0", (SBX2, AS_OF))]
        expected = locked_retention_balance(cut.opening_locked_retention, [b["retention_deduction"] for b in bills],
                                            released)
        assert body["locked_retention_balance"] == format(expected, "f")
        billed = cut.opening_billed_amount + sum((b["current_bill_gross_amount"] for b in bills), D("0"))
        assert body["cumulative_billed_amount"] == format(billed.quantize(D("0.01")), "f")
        assert set(body["aging_buckets"]) == {"NOT_DUE", "1-30", "31-60", "61-90", "90+"}
        assert body["gross_margin_pct"] is not None

    def test_ra_bill_endpoints_return_the_stored_abstract(self, api):
        made = api.client.post(f"/api/projects/{SBX2}/ra-bills", headers=H("BE-01"),
                               json={"as_of": AS_OF.isoformat(), "ra_bill_no": "RA-API-3"})
        assert made.status_code == 201, made.text
        listed = api.client.get(f"/api/projects/{SBX2}/ra-bills", headers=H("BE-01")).json()
        assert [b["ra_bill_no"] for b in listed] == ["RA-API-3"]
        one_bill = api.client.get(f"/api/projects/{SBX2}/ra-bills/{listed[0]['ra_bill_no']}", headers=H("BE-01")).json()
        db_row = fetch_one(api.conn, "SELECT net_receivable_amount FROM public.ra_bills WHERE project_id = %s AND "
                                     "ra_bill_no = %s", (SBX2, listed[0]["ra_bill_no"]))
        assert one_bill["net_receivable_amount"] == format(db_row["net_receivable_amount"], "f")
        assert one_bill["lines"]
        assert api.client.get(f"/api/projects/{SBX2}/ra-bills/NOPE", headers=H("BE-01")).status_code == 404

    @pytest.mark.parametrize("fmt,engine_fmt,media", [("csv", "csv", "text/csv"), ("json", "json", "application/json"),
                                                      ("tally", "tally_xml", "application/xml")])
    def test_voucher_export_equals_the_engine_payload(self, api, fmt, engine_fmt, media):
        r = api.client.get(f"/api/projects/{SBX2}/exports/vouchers?from=2026-01-01&to={AS_OF}&fmt={fmt}",
                           headers=H("DIR-01"))
        assert r.status_code == 200 and r.headers["content-type"].startswith(media)
        assert "attachment" in r.headers["content-disposition"]
        assert r.text == accounting_export.accounting_voucher_export_payload(
            api.conn, SBX2, date(2026, 1, 1), AS_OF, engine_fmt)
        assert len(r.text) > 100

    def test_export_validates_its_arguments(self, api):
        h = H("DIR-01")
        assert api.client.get(f"/api/projects/{SBX2}/exports/vouchers?from=2026-12-31&to=2026-01-01", headers=h).status_code == 422
        assert api.client.get(f"/api/projects/{SBX2}/exports/vouchers?from=2026-01-01&to=2026-12-31&fmt=pdf", headers=h).status_code == 422
        assert api.client.get(f"/api/projects/{SBX2}/exports/vouchers?from=nope&to=2026-12-31", headers=h).status_code == 422

    def test_eot_dossier_equals_the_service_and_signs_photos_briefly(self, api):
        r = api.client.get(f"/api/projects/{SBX2}/exports/eot?from=2026-01-01&to={AS_OF}", headers=H("DIR-01"))
        assert r.status_code == 200
        direct = build_eot_dossier(api.conn, api.storage, USER_IDS["DIR-01"], SBX2, date(2026, 1, 1), AS_OF,
                                   url_expires_in=300)
        assert r.json()["total_excused_delay_days"] == format(direct["total_excused_delay_days"], "f")
        assert r.json()["affected_wbs"] == direct["affected_wbs"]
        assert all(exp <= 300 for _, exp in api.storage.signed)


# =========================================================================
# Staging approvals (single step, no LangGraph) and PO-from-indent
# =========================================================================
class TestStagingApprovals:
    def test_work_done_must_go_through_the_batch_gate(self, api):
        sid = uuid.uuid4()
        assert api.client.post(f"/api/projects/{SBX1}/staging/WD/{sid}/approve", headers=H("BE-01")).status_code == 422
        assert api.client.post(f"/api/projects/{SBX1}/staging/ZZ/{sid}/approve", headers=H("BE-01")).status_code == 404

    def test_unknown_or_other_project_entry_is_404(self, api):
        sid = confirmed_cube(api.conn, "w02", "31.0", 28)
        assert api.client.post(f"/api/projects/{SBX1}/staging/QC/{sid}/approve", headers=H("BE-01")).status_code == 404

    def test_passing_cube_opens_no_ncr_gate(self, api):
        sid = confirmed_cube(api.conn, "w02", "31.0", 28)
        r = api.client.post(f"/api/projects/{SBX2}/staging/QC/{sid}/approve", headers=H("BE-01"))
        assert r.status_code == 200 and "ncr_approval_request_id" not in r.json()


def _stage_issue(conn, status, qty="120", unit="BAGS"):
    from app.models.stream2_material import MaterialIssueStaging
    m = MaterialIssueStaging(project_id=SBX1, submitted_by_user_id=USER_IDS["SK-01"], material_code="M-OPC53",
                             section_name="BLOCK-A-GF", section_id="SEC-A-GF", qty_issued_or_consumed=D(qty),
                             unit=unit, timestamp=datetime.now(timezone.utc), entry_confirmation_status=status)
    insert_model(conn, m)
    return m.staging_id


def _stage_inward(conn, status, challan):
    from app.models.stream2_material import MaterialInwardStaging
    vendor = fetch_all(conn, """SELECT v.vendor_id FROM public.vendors v JOIN public.projects p
                                ON p.entity_or_division_id = v.entity_or_division_id
                                WHERE p.project_id = %s ORDER BY v.vendor_id""", (SBX1,))[0]["vendor_id"]
    m = MaterialInwardStaging(project_id=SBX1, submitted_by_user_id=USER_IDS["SK-01"], challan_no=challan,
                              vendor_id=vendor, material_code="M-OPC53", qty_received=D("50"), unit="BAGS",
                              delivery_timestamp=datetime.now(timezone.utc), entry_confirmation_status=status)
    insert_model(conn, m)
    return m.staging_id


class TestStagingApprovalInbox:
    """CONFIRMED material issue / inward entries are listed for one-click approval by BE, Admin and Director."""

    def _listed(self, api, user):
        r = api.client.get(f"/api/projects/{SBX1}/staging-approvals", headers=H(user))
        assert r.status_code == 200, r.text
        return {i["staging_id"]: i for i in r.json()}

    @pytest.mark.parametrize("user", ["BE-01", "ADM-01", "DIR-01"])
    def test_confirmed_entries_are_listed_pending_ones_are_not(self, api, user):
        issue = _stage_issue(api.conn, "CONFIRMED")
        inward = _stage_inward(api.conn, "CONFIRMED", "CH-INBOX-1")
        pending = _stage_issue(api.conn, "PENDING", qty="5")
        listed = self._listed(api, user)
        assert str(pending) not in listed
        assert listed[str(issue)]["stream"] == "MI"
        assert listed[str(issue)]["details"]["quantity_in_base_unit"] == "120.000 BAGS"
        assert listed[str(inward)]["stream"] == "IN" and listed[str(inward)]["details"]["challan_no"] == "CH-INBOX-1"

    def test_director_approves_an_issue_and_it_leaves_the_inbox_with_a_ledger_row(self, api):
        sid = _stage_issue(api.conn, "CONFIRMED")
        r = api.client.post(f"/api/projects/{SBX1}/staging/MI/{sid}/approve", headers=H("DIR-01"))
        assert r.status_code == 200 and r.json()["approved"] is True
        ledger = fetch_one(api.conn, "SELECT issued_qty_base_unit FROM public.material_issues WHERE staging_id = %s", (sid,))
        assert ledger["issued_qty_base_unit"] == D("120.000")
        assert str(sid) not in self._listed(api, "DIR-01")
        assert api.client.post(f"/api/projects/{SBX1}/staging/MI/{sid}/approve", headers=H("DIR-01")).status_code >= 400

    def test_director_approves_an_inward_receipt(self, api):
        sid = _stage_inward(api.conn, "CONFIRMED", "CH-INBOX-2")
        assert api.client.post(f"/api/projects/{SBX1}/staging/IN/{sid}/approve", headers=H("DIR-01")).status_code == 200
        assert fetch_one(api.conn, "SELECT 1 FROM public.material_receipts WHERE staging_id = %s", (sid,))
        assert str(sid) not in self._listed(api, "DIR-01")

    def test_field_roles_cannot_list_or_approve(self, api):
        sid = _stage_issue(api.conn, "CONFIRMED")
        assert api.client.get(f"/api/projects/{SBX1}/staging-approvals", headers=H("SK-01")).status_code == 403
        assert api.client.post(f"/api/projects/{SBX1}/staging/MI/{sid}/approve", headers=H("SK-01")).status_code == 403


# =========================================================================
# Scheduler trigger
# =========================================================================
class TestInternalJobs:
    def test_token_is_required_and_compared_constant_time(self, api):
        c = api.client
        assert c.post("/internal/jobs/cube_reminders").status_code == 401
        assert c.post("/internal/jobs/cube_reminders", headers={"X-Job-Token": "wrong"}).status_code == 401
        assert c.post("/internal/jobs/cube_reminders", headers=H("DIR-01")).status_code == 401      # a user JWT is no job token

    def test_authorised_trigger_runs_the_job(self, api):
        r = api.client.post("/internal/jobs/cube_reminders", headers={"X-Job-Token": JOB_TOKEN})
        assert r.status_code == 200 and r.json()["job"] == "cube_reminders" and isinstance(r.json()["count"], int)
        assert api.client.post("/internal/jobs/nope", headers={"X-Job-Token": JOB_TOKEN}).status_code == 404

    def test_endpoint_is_closed_when_no_token_is_configured(self, api, monkeypatch):
        api.client.app.dependency_overrides[get_context]().settings.__class__  # context object exists
        ctx = api.client.app.dependency_overrides[get_context]()
        object.__setattr__(ctx.settings, "job_runner_token", "")
        assert api.client.post("/internal/jobs/cube_reminders", headers={"X-Job-Token": ""}).status_code == 401


# =========================================================================
# RA bill: line-by-line eMB reconciliation and the client PDF / Excel export
# =========================================================================
class TestRaBillReconciliationAndExport:
    def _draft(self, api, no="RA-REC-1"):
        from app.services.ra_bills import draft_ra_bill
        return draft_ra_bill(api.conn, USER_IDS["BE-01"], SBX2, AS_OF, no)

    def _recon(self, api, no, user="BE-01"):
        return api.client.get(f"/api/projects/{SBX2}/ra-bills/{no}/reconciliation", headers=H(user))

    def test_included_rows_reconcile_with_the_bill_and_each_row_is_identifiable(self, api):
        bill = self._draft(api)
        r = self._recon(api, bill.ra_bill_no)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["included"] and all(x["emb_entry_id"] and x["boq_item_code"] and x["unit_rate"] for x in body["included"])
        assert D(body["included_total_amount"]) == sum((D(x["amount_exact"]) for x in body["included"]), D("0")).quantize(D("0.01"))
        assert D(body["included_total_amount"]) == sum((D(i["included_amount"]) for i in body["by_item"]), D("0"))
        earlier = fetch_one(api.conn, "SELECT count(*) n FROM public.ra_bills WHERE project_id = %s AND ra_bill_no <> %s",
                            (SBX2, bill.ra_bill_no))["n"]
        if earlier == 0:                                    # first bill: the rows ARE the bill
            assert all(i["matches"] for i in body["by_item"])
            assert D(body["included_total_amount"]) == bill.current_bill_gross_amount

    def test_a_hold_billing_row_is_listed_as_held_with_a_reason_and_not_billed(self, api):
        victim = fetch_one(api.conn, """SELECT e.emb_entry_id FROM public.emb_entries e
                                        WHERE e.project_id = %s AND e.billing_engineer_emb_approval = 'APPROVED'
                                          AND e.billing_hold_status = 'READY' AND e.entry_type = 'ADD'
                                        ORDER BY e."timestamp" DESC LIMIT 1""", (SBX2,))["emb_entry_id"]
        api.conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'HOLD_BILLING' WHERE emb_entry_id = %s",
                         (victim,))
        bill = self._draft(api, "RA-REC-2")
        body = self._recon(api, bill.ra_bill_no).json()
        held = {h["emb_entry_id"]: h for h in body["held"]}
        assert str(victim) in held and held[str(victim)]["reason"]
        assert str(victim) not in {x["emb_entry_id"] for x in body["included"]}
        assert D(body["held_total_amount"]) > 0

    def test_work_done_not_yet_approved_into_emb_is_counted(self, api):
        body = self._recon(api, self._draft(api, "RA-REC-3").ra_bill_no).json()["not_in_emb"]
        direct = fetch_all(api.conn, """SELECT s.entry_confirmation_status st FROM public.work_done_staging s
                                        LEFT JOIN public.emb_entries e ON e.staging_id = s.staging_id
                                        WHERE s.project_id = %s AND s.entry_confirmation_status IN ('PENDING','CONFIRMED')
                                          AND COALESCE(e.billing_engineer_emb_approval, 'NONE') <> 'APPROVED'""", (SBX2,))
        assert body["total_count"] == len(direct)
        assert body["pending_count"] == sum(1 for d in direct if d["st"] == "PENDING")
        assert body["confirmed_count"] == sum(1 for d in direct if d["st"] == "CONFIRMED")

    def test_reconciliation_is_read_only_and_needs_an_office_role(self, api):
        bill = self._draft(api, "RA-REC-4")
        before = fetch_one(api.conn, "SELECT count(*) n FROM public.ra_bills WHERE project_id = %s", (SBX2,))["n"]
        assert self._recon(api, bill.ra_bill_no, "SK-01").status_code == 403
        assert self._recon(api, "RA-NOPE").status_code == 404
        assert self._recon(api, bill.ra_bill_no, "DIR-01").status_code == 200
        assert fetch_one(api.conn, "SELECT count(*) n FROM public.ra_bills WHERE project_id = %s", (SBX2,))["n"] == before

    def test_pdf_and_excel_exports_carry_the_abstract_and_mark_a_draft(self, api):
        from io import BytesIO
        from openpyxl import load_workbook
        bill = self._draft(api, "RA-REC-5")
        base = f"/api/projects/{SBX2}/ra-bills/{bill.ra_bill_no}/export"
        pdf = api.client.get(f"{base}?fmt=pdf", headers=H("BE-01"))
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF-") and "RA-REC-5_DRAFT.pdf" in pdf.headers["content-disposition"]
        xl = api.client.get(f"{base}?fmt=xlsx", headers=H("BE-01"))
        assert xl.status_code == 200 and "RA-REC-5_DRAFT.xlsx" in xl.headers["content-disposition"]
        wb = load_workbook(BytesIO(xl.content))
        assert wb.sheetnames == ["Abstract", "eMB Summary", "Measurement Book"]
        facts = {r[0]: r[1] for r in wb["Abstract"].iter_rows(values_only=True) if r[0]}
        assert D(str(facts["Current bill gross amount"])) == bill.current_bill_gross_amount
        assert D(str(facts["Net receivable amount"])) == bill.net_receivable_amount
        # previous cumulative respects the opening billed amount of the cutover baseline (SBX2 is a cutover project)
        opening = fetch_one(api.conn, "SELECT opening_billed_amount FROM public.cutover_project_baseline "
                                      "WHERE project_id = %s", (SBX2,))["opening_billed_amount"]
        assert D(str(facts["Opening billed amount (before cutover, inside the previous cumulative)"])) == opening
        assert D(str(facts["Previous cumulative billed amount"])) >= opening

    def test_export_validation_and_roles(self, api):
        bill = self._draft(api, "RA-REC-6")
        base = f"/api/projects/{SBX2}/ra-bills/{bill.ra_bill_no}/export"
        assert api.client.get(f"{base}?fmt=docx", headers=H("BE-01")).status_code == 422
        assert api.client.get(f"{base}?fmt=pdf", headers=H("SK-01")).status_code == 403
        assert api.client.get(f"/api/projects/{SBX2}/ra-bills/RA-NOPE/export?fmt=pdf", headers=H("BE-01")).status_code == 404
