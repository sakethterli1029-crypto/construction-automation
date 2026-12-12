"""Slice 3 verification: signed webhook, allow-list, idempotency, fuzzy sections,
Streams #1 and #2 end to end. Meta, Storage and Gemini are fakes; the database
and the deterministic engine are real.
"""
import json
import threading
import time
import uuid
from datetime import date, datetime
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import connect, fetch_all, fetch_one
from app.engine.decimal_utils import IST
from app.main import create_app
from app.matching.section_matcher import Section, match_section
from app.parsing.guards import (
    ParseRejected, check_provenance, parse_length_m, parse_weight_kg, resolve_unit,
)
from app.parsing.prompts import load_glossary
from app.parsing.schemas import (
    FieldConfidence, ParsedChallan, ParsedMaterialIssue, ParsedMessage, ParsedWorkDone,
)
from app.services.media import signed_media_url
from app.services.promotion import (
    ApprovalError, approve_material_inward, approve_material_issue, approve_work_done,
)
from app.services.stock_status import load_stock_status
from app.webhook.dispatcher import Services
from app.webhook.router import PATH, get_services
from app.webhook.security import sign
from scripts.generate_fake_project import SBX1, SBX2, USER_IDS, USERS, sandbox_1_spec

D = Decimal
SECRET = "test-app-secret"
VERIFY_TOKEN = "test-verify-token"
PHONE = {u[0]: u[4] for u in USERS}
MESSAGE_TIME = int(datetime(2026, 12, 10, 12, 0, tzinfo=IST).timestamp())


# =========================================================================
# Fakes
# =========================================================================
class FakeWhatsApp:
    def __init__(self):
        self.sent = []

    def get_media(self, media_id):
        return b"\xff\xd8fake-jpeg-bytes", "image/jpeg"

    def send_text(self, to, body):
        self.sent.append({"kind": "text", "to": to, "body": body})

    def send_buttons(self, to, body, buttons):
        self.sent.append({"kind": "buttons", "to": to, "body": body, "ids": [b[0] for b in buttons],
                          "titles": [b[1] for b in buttons]})

    def send_list(self, to, body, button_label, rows):
        self.sent.append({"kind": "list", "to": to, "body": body, "ids": [r[0] for r in rows],
                          "titles": [r[1] for r in rows]})

    @property
    def last(self):
        return self.sent[-1]


class FakeStorage:
    def __init__(self):
        self.uploads, self.signed = [], []

    def upload_private(self, object_path, data, content_type):
        self.uploads.append((object_path, data, content_type))
        return f"site-media/{object_path}"

    def signed_url(self, storage_path, expires_in):
        self.signed.append((storage_path, expires_in))
        return f"https://example.invalid/sign/{storage_path}?token=t"


class FakeParser:
    def __init__(self):
        self.result = ParsedMessage()
        self.calls = 0
        self.delay = 0.0

    def parse(self, prompt, image=None):
        self.calls += 1
        time.sleep(self.delay)
        return self.result


def make_settings() -> Settings:
    return Settings(
        meta_app_secret=SECRET, whatsapp_verify_token=VERIFY_TOKEN, whatsapp_system_user_token="x",
        whatsapp_phone_number_id="1", whatsapp_graph_api_version="v21.0", gemini_api_key="x",
        gemini_model="x", supabase_url="https://example.invalid", supabase_service_role_key="x",
        supabase_media_bucket="site-media", signed_url_ttl_seconds=300,
    )


class Harness:
    def __init__(self, connector):
        self.whatsapp, self.storage, self.parser = FakeWhatsApp(), FakeStorage(), FakeParser()
        self.services = Services(make_settings(), connector, self.whatsapp, self.storage, self.parser)
        self.app = create_app()
        self.app.dependency_overrides[get_services] = lambda: self.services
        self.client = TestClient(self.app)

    def post_raw(self, raw: bytes, signature):
        headers = {"Content-Type": "application/json"}
        if signature is not None:
            headers["X-Hub-Signature-256"] = signature
        return self.client.post(PATH, content=raw, headers=headers)

    def post(self, message: dict) -> str:
        raw = envelope(message)
        response = self.post_raw(raw, sign(raw, SECRET))
        assert response.status_code == 200, response.text
        (result,) = response.json()["results"]
        return result

    # -- message helpers ----------------------------------------------------
    def text(self, user, body, parsed=None, message_id=None):
        if parsed is not None:
            self.parser.result = parsed
        msg = message(PHONE[user], "text", message_id, text={"body": body})
        self.post(msg)
        return msg["id"]

    def photo(self, user, parsed, caption=None):
        self.parser.result = parsed
        image = {"id": "MEDIA-1", "mime_type": "image/jpeg"}
        if caption:
            image["caption"] = caption
        msg = message(PHONE[user], "image", image=image)
        self.post(msg)
        return msg["id"]

    def tap(self, user, reply_id):
        kind = "list_reply" if reply_id.startswith(("SEC", "PRJ", "VEN", "MORE", "AST", "POUR")) else "button_reply"
        return self.post(message(PHONE[user], "interactive",
                                 interactive={"type": kind, kind: {"id": reply_id, "title": "t"}}))


def message(phone, kind, message_id=None, **content) -> dict:
    return {"from": phone.lstrip("+"), "id": message_id or f"wamid.TEST{uuid.uuid4().hex}",
            "timestamp": str(MESSAGE_TIME), "type": kind, **content}


def envelope(*messages) -> bytes:
    return json.dumps({"object": "whatsapp_business_account", "entry": [
        {"id": "1", "changes": [{"field": "messages", "value": {"messages": list(messages)}}]}]}).encode()


def work_done(section, code, length=None, breadth=None, depth=None, count=None) -> ParsedMessage:
    return ParsedMessage(intent="WORK_DONE", work_done=ParsedWorkDone(
        section_name=section, boq_item_code=code, length_m=length, breadth_m=breadth,
        depth_or_height_m=depth, count_or_raw_qty=count))


def issue(section, qty, unit, code="M-OPC53") -> ParsedMessage:
    return ParsedMessage(intent="MATERIAL_ISSUE", material_issue=ParsedMaterialIssue(
        section_name=section, material_code=code, qty_issued_or_consumed=qty, unit=unit))


def challan(challan_no, vendor="Sandbox Cement Traders", confidences=None, **overrides) -> ParsedMessage:
    fields = dict(challan_no=challan_no, vendor_name=vendor, po_number="PO-SBX1-001", material_code="M-OPC53",
                  qty_received="10", unit="MT")
    fields.update(overrides)
    scores = {"challan_no": 0.98, "vendor_name": 0.96, "po_number": 0.95, "qty_received": 0.97, "unit": 0.99}
    scores.update(confidences or {})
    return ParsedMessage(intent="MATERIAL_INWARD", challan=ParsedChallan(
        field_confidences=[FieldConfidence(field=k, confidence=v) for k, v in scores.items()], **fields))


def _no_database():
    raise AssertionError("this request must be rejected before touching the database")


@pytest.fixture
def offline():
    return Harness(_no_database)


# =========================================================================
# 1. Signature verification (no database)
# =========================================================================
class TestSignature:
    RAW = envelope(message("+919000010004", "text", text={"body": "hi"}))

    def test_missing_signature_401(self, offline):
        assert offline.post_raw(self.RAW, None).status_code == 401

    @pytest.mark.parametrize("signature", [
        "sha256=" + "0" * 64, "garbage", sign(RAW, "wrong-secret"), sign(RAW, SECRET).replace("sha256=", "sha1=")])
    def test_invalid_signature_403(self, offline, signature):
        assert offline.post_raw(self.RAW, signature).status_code == 403

    def test_tampered_body_403(self, offline):
        assert offline.post_raw(self.RAW + b" ", sign(self.RAW, SECRET)).status_code == 403

    def test_unconfigured_secret_fails_closed(self, offline):
        offline.services.settings = Settings(**{**make_settings().__dict__, "meta_app_secret": ""})
        assert offline.post_raw(self.RAW, sign(self.RAW, SECRET)).status_code == 503

    def test_valid_status_callback_is_accepted_and_ignored(self, offline):
        raw = json.dumps({"entry": [{"changes": [{"value": {"statuses": [{"status": "read"}]}}]}]}).encode()
        response = offline.post_raw(raw, sign(raw, SECRET))
        assert response.status_code == 200 and response.json() == {"status": "ok", "results": []}

    def test_get_challenge(self, offline):
        params = {"hub.mode": "subscribe", "hub.verify_token": VERIFY_TOKEN, "hub.challenge": "1234"}
        response = offline.client.get(PATH, params=params)
        assert response.status_code == 200 and response.text == "1234"
        assert offline.client.get(PATH, params={**params, "hub.verify_token": "nope"}).status_code == 403


# =========================================================================
# 4 (matcher) + deterministic parser guards (no database)
# =========================================================================
def sbx1_sections():
    spec = sandbox_1_spec()
    allocated = {sid for shares in spec["alloc"].values() for sid, _ in shares}
    return [Section(sid, name) for sid, name, _ in spec["sections"] if sid in allocated]


class TestSectionMatcher:
    @pytest.mark.parametrize("typed, section_id", [
        ("BLOCK-A-FL1-SLAB", "SEC-A-FL1"), ("blok a foundtion", "SEC-A-FDN"),
        ("A block 1st floor chhat", "SEC-A-FL1"), ("blk a doosri manzil slab", "SEC-A-FL2"),
        ("Blk-A  pehli manzil ka slab", "SEC-A-FL1"), ("a blok teesri manzil", "SEC-A-FL3"),
        ("block a grnd flr", "SEC-A-GF"), ("terace block a", "SEC-A-TER"), ("RWH tanki", "SEC-EXT-RWH"),
    ])
    def test_hinglish_and_misspellings_auto_map(self, typed, section_id):
        result = match_section(typed, sbx1_sections(), load_glossary()["section_aliases"][SBX1])
        assert result.matched is not None and result.matched.section_id == section_id

    @pytest.mark.parametrize("typed", [
        "slab", "block slab", "block", "xyz tower", "kuch bhi", "", None,
        "blk b fl1 slab",   # there is no Block B
        "blk a fl4 slab",   # there is no 4th floor
    ])
    def test_ambiguous_or_unknown_is_never_guessed(self, typed):
        result = match_section(typed, sbx1_sections(), load_glossary()["section_aliases"][SBX1])
        assert result.matched is None
        assert len(result.ranked) == len(sbx1_sections())


class TestGuards:
    def test_value_computed_by_llm_is_rejected(self):
        with pytest.raises(ParseRejected):
            check_provenance({"length_m": "11.25"}, "slab 12.5 x 0.9", [])

    def test_one_number_cannot_justify_two_fields(self):
        with pytest.raises(ParseRejected):
            check_provenance({"length_m": "6", "breadth_m": "6"}, "slab 6 x 12", [])

    def test_digits_inside_codes_do_not_count(self):
        with pytest.raises(ParseRejected):
            check_provenance({"length_m": "25"}, "RCC-SLB-M25 slab", ["RCC-SLB-M25"])

    @pytest.mark.parametrize("raw, source, metres", [
        ("150mm", "12 x 6 x 150mm", "0.150"), ("150", "12 x 6 x 150 mm", "0.150"),
        ("45 cm", "depth 45 cm", "0.450"), ("10 ft", "10 ft wall", "3.048"), ("12.5", "12.5 x 6", "12.500"),
    ])
    def test_length_units_converted_in_python(self, raw, source, metres):
        assert parse_length_m(raw, source) == D(metres)

    def test_weighbridge_tonnes_to_kg(self):
        assert parse_weight_kg("8.45 MT") == D("8450.000")

    @pytest.mark.parametrize("typed, available, unit", [
        ("bori", {"BAGS", "MT", "KG"}, "BAGS"), ("tonne", {"MT", "KG"}, "MT"), ("MT", {"TON", "KG"}, "TON"),
        ("ltr", {"LITERS"}, "LITERS"),
    ])
    def test_unit_aliases(self, typed, available, unit):
        assert resolve_unit(typed, available) == unit

    def test_unknown_unit_rejected(self):
        with pytest.raises(ParseRejected):
            resolve_unit("truck", {"CUM"})


# =========================================================================
# Database-backed tests
# =========================================================================
TRACKED = (  # delete order respects foreign keys
    ("whatsapp_webhook_events", "message_id"), ("variation_orders", "variation_order_id"),
    ("hindrance_log", "hindrance_id"), ("qa_qc_checks", "qa_qc_check_id"), ("machinery_logs", "log_id"),
    ("attendance_register", "attendance_id"), ("site_indents", "indent_id"),
    ("emb_entries", "emb_entry_id"), ("material_receipts", "receipt_id"), ("material_issues", "issue_id"),
    ("hindrance_staging", "staging_id"), ("qa_qc_staging", "staging_id"), ("machinery_log_staging", "staging_id"),
    ("attendance_staging", "staging_id"), ("site_indent_staging", "staging_id"),
    ("cube_test_reminders", "reminder_id"), ("pour_batches", "pour_batch_id"),
    ("work_done_staging", "staging_id"), ("material_inward_staging", "staging_id"),
    ("material_issue_staging", "staging_id"),
)


def _ids(db, table, key):
    return {r[key] for r in fetch_all(db, f"SELECT {key} FROM public.{table}")}


@pytest.fixture
def db(seeded_db):
    """Webhook requests commit for real; every row a test creates is removed after it."""
    with connect(seeded_db) as c:
        before = {table: _ids(c, table, key) for table, key in TRACKED}
        try:
            yield c
        finally:
            for table, key in TRACKED:
                new = list(_ids(c, table, key) - before[table])
                if new:
                    c.execute(f"DELETE FROM public.{table} WHERE {key} = ANY(%s)", (new,))


@pytest.fixture
def wa(seeded_db, db):
    return Harness(lambda: connect(seeded_db))


def event(db, message_id):
    return fetch_one(db, "SELECT * FROM public.whatsapp_webhook_events WHERE message_id = %s", (message_id,))


def staged(db, message_id, table="work_done_staging"):
    ev = event(db, message_id)
    assert ev["staging_table"] == table, ev
    return fetch_one(db, f"SELECT * FROM public.{table} WHERE staging_id = %s", (ev["staging_id"],))


def count(db, table):
    return fetch_one(db, f"SELECT count(*) AS n FROM public.{table}")["n"]


def button(card, prefix):
    return next(i for i in card["ids"] if i.startswith(prefix))


BACKFILL_TEXT = "blok a foundtion EW-BKF-01 10 x 5 x 0.5"
BACKFILL = work_done("blok a foundtion", "EW-BKF-01", "10", "5", "0.5")


class TestAllowList:
    def test_unregistered_number_ignored(self, wa, db):
        before = count(db, "work_done_staging")
        msg = message("+919999999999", "text", text={"body": BACKFILL_TEXT})
        assert wa.post(msg) == "IGNORED_SENDER"
        ev = event(db, msg["id"])
        assert ev["sender_user_id"] is None and ev["raw_message"] == {}
        assert count(db, "work_done_staging") == before
        assert wa.whatsapp.sent == [] and wa.parser.calls == 0

    def test_inactive_user_ignored(self, wa, db):
        db.execute("UPDATE public.user_roles SET is_active = false WHERE user_id = %s", (USER_IDS["SE-01"],))
        try:
            before = count(db, "work_done_staging")
            msg_id = wa.text("SE-01", BACKFILL_TEXT, BACKFILL)
            assert event(db, msg_id)["processing_status"] == "IGNORED_SENDER"
            assert count(db, "work_done_staging") == before and wa.parser.calls == 0
        finally:
            db.execute("UPDATE public.user_roles SET is_active = true WHERE user_id = %s", (USER_IDS["SE-01"],))

    def test_voice_note_is_not_processed(self, wa, db):
        msg = message(PHONE["SE-01"], "audio", audio={"id": "A1"})
        assert wa.post(msg) == "UNSUPPORTED"
        assert wa.parser.calls == 0 and wa.storage.uploads == []
        assert "only read text" in wa.whatsapp.last["body"]

    def test_someone_else_cannot_confirm_my_entry(self, wa, db):
        msg_id = wa.text("SE-01", BACKFILL_TEXT, BACKFILL)
        wa.tap("SUP-01", button(wa.whatsapp.last, "CNF"))
        assert staged(db, msg_id)["entry_confirmation_status"] == "PENDING"
        assert "could not find" in wa.whatsapp.last["body"]


class TestIdempotency:
    def test_replayed_delivery_creates_one_row(self, wa, db):
        before = count(db, "work_done_staging")
        wa.parser.result = BACKFILL
        msg = message(PHONE["SE-01"], "text", text={"body": BACKFILL_TEXT})
        assert wa.post(msg) == "PROCESSED"
        assert wa.post(msg) == "DUPLICATE"
        assert count(db, "work_done_staging") == before + 1
        assert wa.parser.calls == 1 and len(wa.whatsapp.sent) == 1

    def test_concurrent_delivery_creates_one_row(self, wa, db):
        before = count(db, "work_done_staging")
        wa.parser.result, wa.parser.delay = BACKFILL, 0.5
        msg = message(PHONE["SE-01"], "text", text={"body": BACKFILL_TEXT})
        raw = envelope(msg)
        barrier, results = threading.Barrier(2), []

        def deliver():
            client = TestClient(wa.app)
            barrier.wait()
            response = client.post(PATH, content=raw, headers={"X-Hub-Signature-256": sign(raw, SECRET)})
            results.extend(response.json()["results"])

        threads = [threading.Thread(target=deliver) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert sorted(results) == ["DUPLICATE", "PROCESSED"]
        assert count(db, "work_done_staging") == before + 1
        assert wa.parser.calls == 1

    def test_double_tap_confirm_confirms_once(self, wa, db):
        msg_id = wa.text("SE-01", BACKFILL_TEXT, BACKFILL)
        confirm_id = button(wa.whatsapp.last, "CNF")
        threads = [threading.Thread(target=wa.tap, args=("SE-01", confirm_id)) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        bodies = [m["body"] for m in wa.whatsapp.sent[1:]]
        assert sum("✅ Confirmed" in b for b in bodies) == 1
        assert sum("already CONFIRMED" in b for b in bodies) == 1
        assert staged(db, msg_id)["entry_confirmation_status"] == "CONFIRMED"


class TestSectionRouting:
    def test_confident_match_sends_confirm_edit_card(self, wa, db):
        msg_id = wa.text("SE-01", BACKFILL_TEXT, BACKFILL)
        card = wa.whatsapp.last
        assert card["kind"] == "buttons" and card["titles"] == ["Confirm", "Edit"]
        assert "BLOCK-A-FDN" in card["body"] and "25.000 CUM" in card["body"]
        row = staged(db, msg_id)
        assert row["section_id"] == "SEC-A-FDN"
        assert row["section_name"] == "blok a foundtion"  # raw text is preserved
        assert row["entry_confirmation_status"] == "PENDING"

    def test_ambiguous_section_sends_list_then_card(self, wa, db):
        msg_id = wa.text("SE-01", "slab RCC-SLB-M25 12.5 x 6 x 0.15",
                         work_done("slab", "RCC-SLB-M25", "12.5", "6", "0.15"))
        picker = wa.whatsapp.last
        assert picker["kind"] == "list"
        # only sections that carry this BOQ item are offered
        assert sorted(picker["titles"]) == [
            "BLOCK-A-FL1-SLAB", "BLOCK-A-FL2-SLAB", "BLOCK-A-FL3-SLAB", "BLOCK-A-GF"]
        assert staged(db, msg_id)["section_id"] is None

        # confirming before choosing a section is refused
        wa.tap("SE-01", f"CNF:WD:{staged(db, msg_id)['staging_id']}")
        assert staged(db, msg_id)["entry_confirmation_status"] == "PENDING"

        wa.tap("SE-01", next(i for i in picker["ids"] if i.endswith("SEC-A-FL2")))
        card = wa.whatsapp.last
        assert card["kind"] == "buttons" and "BLOCK-A-FL2-SLAB" in card["body"]
        assert "11.250 CUM" in card["body"]
        assert staged(db, msg_id)["section_id"] == "SEC-A-FL2"
        wa.tap("SE-01", button(card, "CNF"))
        assert staged(db, msg_id)["entry_confirmation_status"] == "CONFIRMED"

    def test_edit_discards_the_draft(self, wa, db):
        msg_id = wa.text("SE-01", BACKFILL_TEXT, BACKFILL)
        wa.tap("SE-01", button(wa.whatsapp.last, "EDT"))
        assert staged(db, msg_id)["entry_confirmation_status"] == "REJECTED"

    def test_number_not_in_message_creates_nothing(self, wa, db):
        before = count(db, "work_done_staging")
        msg_id = wa.text("SE-01", "blk a fdn EW-BKF-01 10 x 5", work_done("blk a fdn", "EW-BKF-01", "50"))
        assert count(db, "work_done_staging") == before
        assert "not in your message" in event(db, msg_id)["error_detail"]

    def test_photo_without_typed_measurement_is_refused(self, wa, db):
        before = count(db, "work_done_staging")
        wa.photo("SE-01", BACKFILL)  # the model "read" dimensions off a site photo
        assert count(db, "work_done_staging") == before
        assert "caption" in wa.whatsapp.last["body"]

    def test_multi_project_user_picks_project_without_second_llm_call(self, wa, db):
        before = count(db, "work_done_staging")
        msg_id = wa.text("BE-01", BACKFILL_TEXT, BACKFILL)
        picker = wa.whatsapp.last
        assert picker["kind"] == "list" and picker["titles"] == [SBX1, SBX2]
        assert count(db, "work_done_staging") == before
        wa.tap("BE-01", picker["ids"][0])
        assert wa.whatsapp.last["kind"] == "buttons"
        assert staged(db, msg_id)["project_id"] == SBX1 and wa.parser.calls == 1
        wa.tap("BE-01", picker["ids"][0])  # tapping the list again adds nothing
        assert count(db, "work_done_staging") == before + 1


class TestCeiling:
    def test_breach_blocks_confirmation_and_shows_excess(self, wa, db):
        # ceiling for RCC-SLB-M25 in FL1 is 70 CUM; 20 x 10 x 0.4 = 80
        msg_id = wa.text("SE-01", "blk a fl1 slab RCC-SLB-M25 20 x 10 x 0.4",
                         work_done("blk a fl1 slab", "RCC-SLB-M25", "20", "10", "0.4"))
        card = wa.whatsapp.last
        assert card["titles"] == ["Edit"]
        assert "Exceeds section ceiling by 10.000 CUM" in card["body"]

        staging_id = staged(db, msg_id)["staging_id"]
        wa.tap("SE-01", f"CNF:WD:{staging_id}")  # forged / stale Confirm tap
        assert staged(db, msg_id)["entry_confirmation_status"] == "PENDING"
        with pytest.raises(ApprovalError):
            approve_work_done(db, USER_IDS["BE-01"], staging_id)

    def test_confirmed_but_unapproved_work_consumes_the_ceiling(self, wa, db):
        parsed = work_done("blk a fl1 slab", "RCC-SLB-M25", "20", "10", "0.2")  # 40 of 70
        text = "blk a fl1 slab RCC-SLB-M25 20 x 10 x 0.2"
        wa.text("SE-01", text, parsed)
        wa.tap("SE-01", button(wa.whatsapp.last, "CNF"))
        wa.text("SE-01", text, parsed)  # 80 of 70
        assert wa.whatsapp.last["titles"] == ["Edit"]
        assert "by 10.000 CUM" in wa.whatsapp.last["body"]


class TestStream1EndToEnd:
    def test_photo_to_emb_on_cutover_project(self, wa, db):
        caption = "hall pehli manzil RCC-COL-M25 6 nos 0.3 x 0.45 x 3.3"
        msg_id = wa.photo("SE-02", work_done("hall pehli manzil", "RCC-COL-M25", "0.3", "0.45", "3.3", "6"),
                          caption)
        row = staged(db, msg_id)
        assert row["entry_confirmation_status"] == "PENDING" and row["section_id"] == "SEC-H-FF"
        assert row["unit"] == "CUM"

        # private storage: the database holds a path, never a URL
        ((object_path, _, mime),) = wa.storage.uploads
        assert object_path.startswith(f"{SBX2}/2026/12/") and mime == "image/jpeg"
        assert row["live_photo_proof"] == f"site-media/{object_path}"
        assert "http" not in row["live_photo_proof"]
        url = signed_media_url(db, wa.storage, USER_IDS["BE-01"], "WD", row["staging_id"], 300)
        assert "token=" in url and wa.storage.signed == [(row["live_photo_proof"], 300)]
        with pytest.raises(PermissionError):  # SE-01 is not on this project
            signed_media_url(db, wa.storage, USER_IDS["SE-01"], "WD", row["staging_id"], 300)

        with pytest.raises(ApprovalError):  # not confirmed yet
            approve_work_done(db, USER_IDS["BE-01"], row["staging_id"])
        wa.tap("SE-02", button(wa.whatsapp.last, "CNF"))
        assert staged(db, msg_id)["entry_confirmation_status"] == "CONFIRMED"

        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # Security Lock #5
            approve_work_done(db, USER_IDS["SE-02"], row["staging_id"])

        entry = approve_work_done(db, USER_IDS["BE-01"], row["staging_id"])
        saved = fetch_one(db, "SELECT * FROM public.emb_entries WHERE staging_id = %s", (row["staging_id"],))
        # 6 x 0.300 x 0.450 x 3.300 = 2.673 on top of opening_executed_qty 25.500
        assert entry.computed_qty == saved["computed_qty"] == D("2.673")
        assert saved["cumulative_qty"] == D("28.173")
        assert saved["billing_engineer_emb_approval"] == "APPROVED"
        assert saved["billing_hold_status"] == "READY"
        assert saved["approved_by_user_id"] == USER_IDS["BE-01"]
        assert saved["photo_and_gps_audit_link"] == f"storage://private/{row['live_photo_proof']}"
        with pytest.raises(ApprovalError):  # cannot be billed twice
            approve_work_done(db, USER_IDS["BE-01"], row["staging_id"])


class TestChallan:
    def test_duplicate_challan_blocked(self, wa, db):
        before = count(db, "material_inward_staging")
        wa.photo("SK-01", challan("SCT/2612/0999"))
        assert wa.whatsapp.last["kind"] == "buttons"
        second = wa.photo("SK-01", challan("sct/2612/0999"))
        assert "Duplicate challan" in wa.whatsapp.last["body"]
        assert event(db, second)["staging_id"] is None
        assert count(db, "material_inward_staging") == before + 1

    def test_challan_already_in_ledger_blocked(self, wa, db):
        before = count(db, "material_inward_staging")
        wa.photo("SK-01", challan("SCT/2611/0412"))  # seeded receipt
        assert "Duplicate challan" in wa.whatsapp.last["body"]
        assert count(db, "material_inward_staging") == before

    def test_edit_frees_the_challan_for_resubmission(self, wa, db):
        wa.photo("SK-01", challan("SCT/2612/1000", qty_received="100"))
        wa.tap("SK-01", button(wa.whatsapp.last, "EDT"))
        msg_id = wa.photo("SK-01", challan("SCT/2612/1000"))
        assert staged(db, msg_id, "material_inward_staging")["qty_received"] == D("10.000")

    def test_unknown_vendor_asks_with_a_list(self, wa, db):
        msg_id = wa.photo("SK-01", challan("XYZ/1", vendor="Unreadable Co", po_number=None))
        picker = wa.whatsapp.last
        assert picker["kind"] == "list" and "Which vendor" in picker["body"]
        wa.tap("SK-01", next(i for i in picker["ids"] if i.endswith("V-001")))
        row = staged(db, msg_id, "material_inward_staging")
        assert row["vendor_id"] == "V-001" and row["challan_no"] == "XYZ/1"
        assert wa.parser.calls == 1


class TestStream2EndToEnd:
    def test_inward_ocr_and_daily_issue_to_ledgers(self, wa, db):
        # --- gate challan photo, one field hard to read ---
        in_msg = wa.photo("SK-01", challan("SCT/2612/0777", confidences={"qty_received": 0.55}))
        card = wa.whatsapp.last
        assert card["titles"] == ["Confirm", "Edit"]
        assert "please verify: qty_received (55%)" in card["body"]
        assert "200.000 BAGS" in card["body"]  # 10 MT x 20
        inward = staged(db, in_msg, "material_inward_staging")
        assert inward["po_number"] == "PO-SBX1-001"
        assert inward["challan_photo"].startswith(f"site-media/{SBX1}/")
        wa.tap("SK-01", button(card, "CNF"))

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            approve_material_inward(db, USER_IDS["SK-01"], inward["staging_id"])
        receipt = approve_material_inward(db, USER_IDS["BE-01"], inward["staging_id"])
        assert receipt.unit_conversion_factor == D("20")
        assert receipt.received_qty_base_unit == D("200.000")

        # --- daily issue typed in Hinglish ---
        issue_msg = wa.text("SK-01", "300 bori cement blk a fdn", issue("blk a fdn", "300", "bori"))
        card = wa.whatsapp.last
        assert "300.000 BAGS" in card["body"] and "BLOCK-A-FDN" in card["body"]
        # seed: 400 + 200 received - 210 issued, plus today's 200
        assert "Approved stock on site: 590.000 BAGS" in card["body"]
        row = staged(db, issue_msg, "material_issue_staging")
        assert row["unit"] == "BAGS" and row["section_id"] == "SEC-A-FDN"
        wa.tap("SK-01", button(card, "CNF"))
        saved = approve_material_issue(db, USER_IDS["BE-01"], row["staging_id"])
        assert saved.issued_qty_base_unit == D("300.000")

        # --- stock / ROL: in-transit PO quantity suppresses the reorder alert ---
        status = load_stock_status(db, SBX1, "M-OPC53", date(2026, 12, 10))
        assert status.current_site_stock_qty == D("290.000")
        assert status.open_po_pending_qty == D("400.000")  # PO 1200 - 800 received
        assert status.current_site_stock_qty <= status.dynamic_reorder_level_rol
        assert status.current_site_stock_qty + status.open_po_pending_qty > status.dynamic_reorder_level_rol
        assert status.rol_breach_alert_flag is False
        assert status.recommended_order_qty == D("0.000")

    def test_issue_with_unknown_section_uses_list(self, wa, db):
        msg_id = wa.text("SK-01", "5 bags cement udhar", issue("udhar", "5", "bags"))
        picker = wa.whatsapp.last
        assert picker["kind"] == "list"
        wa.tap("SK-01", next(i for i in picker["ids"] if i.endswith("SEC-A-GF")))
        assert "BLOCK-A-GF" in wa.whatsapp.last["body"]
        assert staged(db, msg_id, "material_issue_staging")["section_id"] == "SEC-A-GF"


class TestFailureHandling:
    def test_parser_outage_saves_nothing_and_tells_the_sender(self, wa, db):
        def boom(prompt, image=None):
            raise TimeoutError("gemini down")

        wa.parser.parse = boom
        before = count(db, "work_done_staging")
        msg_id = wa.text("SE-01", BACKFILL_TEXT)
        assert event(db, msg_id)["processing_status"] == "FAILED"
        assert count(db, "work_done_staging") == before
        assert "nothing was saved" in wa.whatsapp.last["body"]
