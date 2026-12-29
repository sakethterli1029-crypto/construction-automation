"""Read-only dashboard views added for the showcase: parsed field captures and the approval decision log.

Runs on the rolled-back `conn` fixture (via the `api` fixture of the Slice 4B suite), so nothing persists.
"""
import json
from decimal import Decimal

from psycopg.types.json import Jsonb

from app.db import fetch_one
from app.parsing.schemas import ParsedMessage
from scripts.generate_fake_project import SBX2, USER_IDS
from test_slice4a_workflows import confirmed_cube
from test_slice4b_langgraph_and_api import H, api, decide  # noqa: F401  (api is a pytest fixture)

D = Decimal
TEXT = "cube 28 day 18.0 comm hall ff slab rcc-slb-m25"


def capture(conn, staging_id, key="wamid.TEST.1"):
    """A processed WhatsApp event whose parsed draft produced `staging_id`."""
    parsed = ParsedMessage.model_validate({"intent": "QA_QC", "qa_qc": {
        "section_name": "comm hall ff slab", "boq_item_code": "RCC-SLB-M25", "cube_test_age_days": "28",
        "compressive_strength_mpa": "18.0",
        "field_confidences": [{"field": "compressive_strength_mpa", "confidence": 0.97}]}}).model_dump(mode="json")
    conn.execute("""INSERT INTO public.whatsapp_webhook_events
        (message_id, sender_phone_e164, sender_user_id, project_id, message_type, raw_message, parsed_draft,
         processing_status, staging_table, staging_id, processed_at)
        VALUES (%s, '+919000010002', %s, %s, 'text', %s, %s, 'PROCESSED', 'qa_qc_staging', %s, now())""",
                 (key, USER_IDS["SE-02"], SBX2, Jsonb({"type": "text"}),
                  Jsonb({"parsed": parsed, "text": TEXT, "photo": "private/path.jpg", "timestamp": "2026-12-12T11:00:00+05:30"}),
                  staging_id))


class TestFieldCaptures:
    def test_parsed_json_confidence_staged_decimal_and_section_match(self, api):
        sid = confirmed_cube(api.conn, "w02", "18.0", 28)
        capture(api.conn, sid)
        body = api.client.get(f"/api/projects/{SBX2}/field-captures", headers=H("BE-01")).json()
        item = next(c for c in body if c["message_id"] == "wamid.TEST.1")
        assert item["parsed"]["qa_qc"]["compressive_strength_mpa"] == "18.0"      # typed text, never a float
        assert item["parsed"]["qa_qc"]["field_confidences"][0]["confidence"] == 0.97
        assert item["section_match"]["auto_mapped"] is True and item["section_match"]["score"] == "100"
        assert item["qa_qc"]["compressive_strength_mpa"] == "18.00" and item["qa_qc"]["approved"] is False
        assert {r["billing_hold_status"] for r in item["qa_qc"]["emb_rows"]} == {"READY"}
        assert "private/path.jpg" not in json.dumps(item)        # the private storage path never leaves the server

    def test_failed_cube_shows_the_pour_on_hold_billing_and_the_ncr(self, api):
        sid = confirmed_cube(api.conn, "w02", "18.0", 28)
        capture(api.conn, sid)
        assert api.client.post(f"/api/projects/{SBX2}/staging/QC/{sid}/approve", headers=H("BE-01")).status_code == 200
        item = next(c for c in api.client.get(f"/api/projects/{SBX2}/field-captures", headers=H("BE-01")).json()
                    if c["message_id"] == "wamid.TEST.1")
        qc = item["qa_qc"]
        assert qc["pass_fail_status"] == "FAIL" and qc["ncr_id"] and qc["target_characteristic_strength_mpa"] == "25.00"
        assert {r["billing_hold_status"] for r in qc["emb_rows"]} == {"HOLD_BILLING"}

    def test_needs_a_token_an_office_role_and_project_membership(self, api):
        url = f"/api/projects/{SBX2}/field-captures"
        assert api.client.get(url).status_code == 401
        assert api.client.get(url, headers=H("SE-02")).status_code == 403          # field roles never use the dashboard
        assert api.client.get("/api/projects/NOT-A-PROJECT/field-captures", headers=H("BE-01")).status_code == 403


class TestApprovalLog:
    def test_director_closure_is_logged_with_who_what_and_outcome(self, api):
        sid = confirmed_cube(api.conn, "w02", "18.0", 28)
        r = api.client.post(f"/api/projects/{SBX2}/staging/QC/{sid}/approve", headers=H("BE-01")).json()
        assert api.client.get(f"/api/projects/{SBX2}/approval-log", headers=H("DIR-01")).json() == []
        assert decide(api, r["ncr_approval_request_id"], "DIR-01", note="core test ordered").status_code == 200
        rows = api.client.get(f"/api/projects/{SBX2}/approval-log", headers=H("DIR-01")).json()
        assert len(rows) == 1
        assert rows[0]["gate_type"] == "NCR_CLOSURE" and rows[0]["subject_ref"] == r["ncr_id"]
        assert rows[0]["decision"] == "APPROVE" and rows[0]["result_status"] == "APPLIED"
        assert rows[0]["decided_by_role"] == "DIRECTOR" and rows[0]["note"] == "core test ordered"
        released = fetch_one(api.conn, "SELECT billing_hold_status FROM public.emb_entries WHERE pour_batch_id = "
                                       "(SELECT pour_batch_id FROM public.qa_qc_checks WHERE ncr_id = %s)", (r["ncr_id"],))
        assert released["billing_hold_status"] == "READY"

    def test_log_is_closed_to_unauthenticated_and_field_users(self, api):
        url = f"/api/projects/{SBX2}/approval-log"
        assert api.client.get(url).status_code == 401
        assert api.client.get(url, headers=H("SE-02")).status_code == 403
