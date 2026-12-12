"""Slice 4A verification: WhatsApp capture for Streams #3-#7 end to end. Meta, Storage and Gemini are
fakes; the database, the deterministic engine and the services are real. Webhook requests commit for
real, so every row a test creates is removed by the TRACKED cleanup in test_whatsapp_webhook.
"""
import threading
from datetime import date
from decimal import Decimal

import pytest

from app.db import fetch_all, fetch_one
from app.parsing.schemas import (
    FieldConfidence, ParsedAttendance, ParsedHindrance, ParsedIndent, ParsedMachineryLog, ParsedMessage,
    ParsedQaQc,
)
from app.services.promotion import approve_hindrance, approve_site_indent
from scripts.generate_fake_project import SBX1, USER_IDS, uid
from test_whatsapp_webhook import (  # noqa: F401  (fixtures are imported so pytest can find them)
    FakeParser, db, wa, button, count, event, message, staged, work_done,
)

D = Decimal


def attendance(**kw):
    fields = dict(subcontractor_id="SC-01", trade="carpenter", morning_muster_headcount="12",
                  wbs_allocated_headcount="10", section_name="blok a foundtion")
    fields.update(kw)
    return ParsedMessage(intent="ATTENDANCE", attendance=ParsedAttendance(**fields))


def machinery(**kw):
    fields = dict(asset_id="AST-EXC-01", section_name="BLOCK-A-FDN", start_meter_reading="1016.50",
                  end_meter_reading="1019.50", diesel_issued_liters="40")
    fields.update(kw)
    return ParsedMessage(intent="MACHINERY_LOG", machinery_log=ParsedMachineryLog(**fields))


def qa(**kw):
    fields = dict(section_name="blk a fdn", cube_test_age_days="28", compressive_strength_mpa="28.5")
    fields.update(kw)
    return ParsedMessage(intent="QA_QC", qa_qc=ParsedQaQc(**fields))


ATT_TEXT = "SC-01 carpenter 12 muster 10 allocated blok a foundtion"
MACH_TEXT = "excavator AST-EXC-01 meter 1016.50 to 1019.50 diesel 40 BLOCK-A-FDN"


# =========================================================================
# Stream #3 attendance
# =========================================================================
class TestAttendance:
    def test_text_to_confirmed_register_entry(self, wa, db):
        msg_id = wa.text("SUP-01", ATT_TEXT, attendance())
        card = wa.whatsapp.last
        assert card["titles"] == ["Confirm", "Edit"]
        assert "Morning muster: 12" in card["body"] and "Allocated to work: 10" in card["body"]
        assert "differ by +2" in card["body"] and "BLOCK-A-FDN" in card["body"]
        row = staged(db, msg_id, "attendance_staging")
        assert (row["subcontractor_id"], row["trade"], row["employment_type"]) == ("SC-01", "CARPENTER", "SUBCONTRACTOR")
        assert row["attendance_date"] == date(2026, 12, 10) and row["gate_biometric_headcount"] is None
        wa.tap("SUP-01", button(card, "CNF"))
        assert staged(db, msg_id, "attendance_staging")["entry_confirmation_status"] == "CONFIRMED"

    def test_same_crew_same_day_cannot_be_recorded_twice(self, wa, db):
        wa.text("SUP-01", ATT_TEXT, attendance())
        wa.tap("SUP-01", button(wa.whatsapp.last, "CNF"))
        msg_id = wa.text("SUP-01", ATT_TEXT, attendance())
        wa.tap("SUP-01", button(wa.whatsapp.last, "CNF"))
        assert "already recorded" in wa.whatsapp.last["body"]
        assert staged(db, msg_id, "attendance_staging")["entry_confirmation_status"] == "PENDING"

    def test_headcount_is_never_counted_from_a_photo(self, wa, db):
        before = count(db, "attendance_staging")
        wa.photo("SUP-01", attendance())                      # photo, no typed numbers
        assert count(db, "attendance_staging") == before
        assert "type the numbers" in wa.whatsapp.last["body"]

    def test_number_the_model_invented_is_rejected(self, wa, db):
        before = count(db, "attendance_staging")
        wa.text("SUP-01", "SC-01 carpenter blok a foundtion", attendance())     # no digits in the message
        assert count(db, "attendance_staging") == before
        assert "not in your message" in wa.whatsapp.last["body"]

    def test_unknown_subcontractor_and_trade_are_refused(self, wa, db):
        before = count(db, "attendance_staging")
        wa.text("SUP-01", "SC-99 carpenter 12 muster", attendance(subcontractor_id="SC-99"))
        assert "not registered" in wa.whatsapp.last["body"]
        wa.text("SUP-01", "12 welders 10 allocated blok a foundtion", attendance(subcontractor_id=None, trade="welder"))
        assert "wage rate" in wa.whatsapp.last["body"]
        assert count(db, "attendance_staging") == before

    def test_hinglish_section_goes_to_one_tap_list(self, wa, db):
        msg_id = wa.text("SUP-01", "SC-01 carpenter 12 muster 10 allocated slab", attendance(section_name="slab"))
        picker = wa.whatsapp.last
        assert picker["kind"] == "list" and staged(db, msg_id, "attendance_staging")["section_id"] is None
        wa.tap("SUP-01", f"CNF:AT:{staged(db, msg_id, 'attendance_staging')['staging_id']}")      # confirm too early
        assert "pick the section" in wa.whatsapp.last["body"]
        wa.tap("SUP-01", next(i for i in picker["ids"] if i.endswith("SEC-A-FDN")))
        assert wa.whatsapp.last["kind"] == "buttons" and "BLOCK-A-FDN" in wa.whatsapp.last["body"]

    def test_double_tap_confirms_once(self, wa, db):
        msg_id = wa.text("SUP-01", ATT_TEXT, attendance())
        confirm_id = button(wa.whatsapp.last, "CNF")
        threads = [threading.Thread(target=wa.tap, args=("SUP-01", confirm_id)) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        bodies = [m["body"] for m in wa.whatsapp.sent[1:]]
        assert sum("✅ Confirmed" in b for b in bodies) == 1 and sum("already CONFIRMED" in b for b in bodies) == 1
        assert staged(db, msg_id, "attendance_staging")["entry_confirmation_status"] == "CONFIRMED"


# =========================================================================
# Stream #4 plant & machinery
# =========================================================================
class TestMachinery:
    def test_text_log_with_fuel_card_then_confirm(self, wa, db):
        msg_id = wa.text("OP-01", MACH_TEXT, machinery())
        card = wa.whatsapp.last
        assert "= 3.00 hours" in card["body"]
        assert "Diesel issued: 40" in card["body"] and "Fuel: 13.33 L/h" in card["body"]
        assert "outside the normal range" in card["body"]       # 13.33 > 12.00 + 10%
        row = staged(db, msg_id, "machinery_log_staging")
        assert row["meter_photo"] is None and row["start_meter_reading"] == D("1016.50")
        wa.tap("OP-01", button(card, "CNF"))
        assert staged(db, msg_id, "machinery_log_staging")["entry_confirmation_status"] == "CONFIRMED"

    def test_rolled_back_meter_is_refused_and_nothing_is_saved(self, wa, db):
        before = count(db, "machinery_log_staging")
        wa.text("OP-01", "AST-EXC-01 meter 1020.00 to 1010.00 diesel 20 BLOCK-A-FDN",
                machinery(start_meter_reading="1020.00", end_meter_reading="1010.00", diesel_issued_liters="20"))
        assert "cannot run backwards" in wa.whatsapp.last["body"]
        assert count(db, "machinery_log_staging") == before

    def test_start_below_the_last_confirmed_reading_is_refused(self, wa, db):
        before = count(db, "machinery_log_staging")
        wa.text("OP-01", "AST-EXC-01 meter 1000.00 to 1004.00 diesel 48 BLOCK-A-FDN",
                machinery(start_meter_reading="1000.00", end_meter_reading="1004.00", diesel_issued_liters="48"))
        assert "cannot be rolled back" in wa.whatsapp.last["body"] and "1016.50" in wa.whatsapp.last["body"]
        assert count(db, "machinery_log_staging") == before

    def test_unnamed_machine_is_picked_from_a_list(self, wa, db):
        msg_id = wa.text("OP-01", "meter 1016.50 to 1019.50 diesel 40 BLOCK-A-FDN", machinery(asset_id=None))
        picker = wa.whatsapp.last
        assert picker["kind"] == "list" and any(i.endswith("AST-EXC-01") for i in picker["ids"])
        wa.tap("OP-01", next(i for i in picker["ids"] if i.endswith("AST-EXC-01")))
        assert "excavator" in wa.whatsapp.last["body"].lower()
        assert staged(db, msg_id, "machinery_log_staging")["asset_id"] == "AST-EXC-01"
        assert wa.parser.calls == 1                                 # resumed from the stored draft

    def test_meter_photo_reading_is_flagged_when_hard_to_read(self, wa, db):
        parsed = machinery(end_meter_reading="1018.50", diesel_issued_liters=None,
                           field_confidences=[FieldConfidence(field="end_meter_reading", confidence=0.5),
                                              FieldConfidence(field="start_meter_reading", confidence=0.97)])
        msg_id = wa.photo("OP-01", parsed)
        body = wa.whatsapp.last["body"]
        assert "Hard to read" in body and "end_meter_reading (50%)" in body
        row = staged(db, msg_id, "machinery_log_staging")
        assert row["meter_photo"] and row["end_meter_reading"] == D("1018.50")

    def test_typed_reading_must_be_in_the_text(self, wa, db):
        before = count(db, "machinery_log_staging")
        wa.text("OP-01", "AST-EXC-01 BLOCK-A-FDN diesel 40", machinery())
        assert count(db, "machinery_log_staging") == before and "not in your message" in wa.whatsapp.last["body"]


# =========================================================================
# Stream #5 indents
# =========================================================================
class TestIndent:
    def parsed(self, **kw):
        fields = dict(material_code="M-OPC53", qty_needed="200", unit="bori", required_by_date="kal",
                      section_name="blk a fdn", urgency_level="URGENT")
        fields.update(kw)
        return ParsedMessage(intent="SITE_INDENT", indent=ParsedIndent(**fields))

    def test_indent_to_draft_rfq_and_po(self, wa, db):
        msg_id = wa.text("SE-01", "cement 200 bori kal blk a fdn", self.parsed())
        card = wa.whatsapp.last
        assert "= 200.000 BAGS" in card["body"] and "Required by: 11-Dec-2026" in card["body"]
        assert "Stock on site:" in card["body"] and "Urgency: URGENT" in card["body"]
        wa.tap("SE-01", button(card, "CNF"))
        row = staged(db, msg_id, "site_indent_staging")
        assert row["entry_confirmation_status"] == "CONFIRMED" and row["unit"] == "BAGS"
        indent = approve_site_indent(db, USER_IDS["BE-01"], row["staging_id"])
        assert indent.qty_needed_base_unit == D("200.000") and indent.unit_conversion_factor == D("1.000000")
        assert indent.draft_rfq_id.startswith("RFQ-") and indent.draft_po_id.startswith("PO-DRAFT-")

    def test_unit_is_normalized_to_the_base_unit(self, wa, db):
        wa.text("SE-01", "cement 5 MT kal blk a fdn", self.parsed(qty_needed="5", unit="MT"))
        assert "= 100.000 BAGS" in wa.whatsapp.last["body"]          # 5 MT x 20 bags per MT

    def test_missing_or_past_date_is_refused(self, wa, db):
        before = count(db, "site_indent_staging")
        wa.text("SE-01", "cement 200 bori blk a fdn", self.parsed(required_by_date=None))
        assert "By when" in wa.whatsapp.last["body"]
        wa.text("SE-01", "cement 200 bori 1 dec blk a fdn", self.parsed(required_by_date="1 dec"))
        assert "past" in wa.whatsapp.last["body"]
        assert count(db, "site_indent_staging") == before

    def test_photo_alone_cannot_create_an_indent(self, wa, db):
        before = count(db, "site_indent_staging")
        wa.photo("SE-01", self.parsed())
        assert count(db, "site_indent_staging") == before and "type the numbers" in wa.whatsapp.last["body"]


# =========================================================================
# Stream #6 hindrances and variations
# =========================================================================
class TestHindrance:
    def parsed(self, **kw):
        fields = dict(section_name="blk a fdn", hindrance_or_variation_type="rain", start_time="10am",
                      end_time="11:30am", description_text="rain stopped excavation")
        fields.update(kw)
        return ParsedMessage(intent="HINDRANCE", hindrance=ParsedHindrance(**fields))

    def test_rain_downtime_computed_in_python(self, wa, db):
        msg_id = wa.text("SE-01", "rain 10am se 11:30am blk a fdn", self.parsed())
        card = wa.whatsapp.last
        assert "= 1.50 h lost" in card["body"] and "Responsible party: WEATHER" in card["body"]
        row = staged(db, msg_id, "hindrance_staging")
        assert row["downtime_hours"] == D("1.50")
        wa.tap("SE-01", button(card, "CNF"))
        log = approve_hindrance(db, USER_IDS["BE-01"], row["staging_id"])
        assert log.downtime_hours == D("1.50") and log.responsibility_party == "WEATHER"

    def test_contractor_caused_delay_is_not_eot_material(self, wa, db):
        wa.text("SE-01", "plywood nahi aaya 10am to 11am blk a fdn",
                self.parsed(hindrance_or_variation_type="material_shortage", responsibility_party="CONTRACTOR",
                            end_time="11am"))
        assert "will not count towards an Extension of Time" in wa.whatsapp.last["body"]

    def test_shortage_needs_a_responsible_party(self, wa, db):
        before = count(db, "hindrance_staging")
        wa.text("SE-01", "cement nahi aaya 10am to 11am blk a fdn",
                self.parsed(hindrance_or_variation_type="material_shortage", end_time="11am"))
        assert "CONTRACTOR or VENDOR" in wa.whatsapp.last["body"] and count(db, "hindrance_staging") == before

    def test_client_extra_opens_an_unsigned_variation_order(self, wa, db):
        msg_id = wa.text("SE-01", "client extra 5 cum soling 10am to 11am blk a fdn SI/ARCH/9",
                         self.parsed(hindrance_or_variation_type="client_extra", end_time="11am",
                                     variation_executed_qty="5", unit="cum", supporting_instruction_ref="SI/ARCH/9"))
        wa.tap("SE-01", button(wa.whatsapp.last, "CNF"))
        row = staged(db, msg_id, "hindrance_staging")
        approve_hindrance(db, USER_IDS["BE-01"], row["staging_id"])
        vo = fetch_one(db, """SELECT v.* FROM public.variation_orders v JOIN public.hindrance_log h USING (hindrance_id)
                              WHERE h.staging_id = %s""", (row["staging_id"],))
        assert vo["executed_qty"] == D("5.000") and vo["variation_order_signed_rate"] is None
        assert vo["supporting_instruction_ref"] == "SI/ARCH/9"

    def test_variation_quantity_only_for_client_extra(self, wa, db):
        before = count(db, "hindrance_staging")
        wa.text("SE-01", "rain 5 cum 10am to 11am blk a fdn", self.parsed(variation_executed_qty="5", unit="cum"))
        assert "only for client extra" in wa.whatsapp.last["body"] and count(db, "hindrance_staging") == before

    def test_end_time_in_the_future_or_before_start_is_refused(self, wa, db):
        before = count(db, "hindrance_staging")
        wa.text("SE-01", "rain 10am to 1pm blk a fdn", self.parsed(end_time="1pm"))      # now is 12:00
        assert "future" in wa.whatsapp.last["body"]
        wa.text("SE-01", "rain 11am to 10am blk a fdn", self.parsed(start_time="11am", end_time="10am"))
        assert "before the start" in wa.whatsapp.last["body"] and count(db, "hindrance_staging") == before


# =========================================================================
# Stream #7 QA/QC and the pour / cube lock
# =========================================================================
class TestQaQc:
    def test_cube_result_with_two_open_pours_asks_which_pour(self, wa, db):
        msg_id = wa.text("SE-01", "cube 28 day 28.5 blk a fdn", qa())
        picker = wa.whatsapp.last
        assert picker["kind"] == "list" and len(picker["ids"]) == 2 and "28-day cube" in picker["body"]
        assert staged(db, msg_id, "qa_qc_staging")["pour_batch_id"] is None
        wa.tap("SE-01", f"CNF:QC:{staged(db, msg_id, 'qa_qc_staging')['staging_id']}")     # too early
        assert "pick the pour" in wa.whatsapp.last["body"]
        wa.tap("SE-01", picker["ids"][0])
        card = wa.whatsapp.last
        assert "Cube strength: 28.50 MPa at 28 days" in card["body"] and "Meets the 25.00 MPa target" in card["body"]
        row = staged(db, msg_id, "qa_qc_staging")
        assert str(row["pour_batch_id"]) == picker["ids"][0].rsplit(":", 1)[1] and row["boq_item_code"] == "RCC-FTG-M25"
        wa.tap("SE-01", button(card, "CNF"))
        assert staged(db, msg_id, "qa_qc_staging")["entry_confirmation_status"] == "CONFIRMED"

    def test_failing_final_result_warns_that_billing_will_be_held(self, wa, db):
        wa.text("SE-01", "cube 28 day 20 blk a fdn", qa(compressive_strength_mpa="20"))
        wa.tap("SE-01", wa.whatsapp.last["ids"][0])
        assert "below the 25.00 MPa target" in wa.whatsapp.last["body"] and "billing will be held" in wa.whatsapp.last["body"]

    def test_seven_day_result_links_the_only_open_pour_and_never_holds(self, wa, db):
        # wd09 already has a Day-7 result waiting; only wd10's pour is open for age 7
        msg_id = wa.text("SE-01", "cube 7 day 10 blk a fdn", qa(cube_test_age_days="7", compressive_strength_mpa="10"))
        card = wa.whatsapp.last
        assert card["kind"] == "buttons" and "looks low" in card["body"] and "billing will be held" not in card["body"]
        assert staged(db, msg_id, "qa_qc_staging")["pour_batch_id"] == uid(f"pour:{SBX1}:wd10")

    def test_lab_slip_photo_is_stored_as_proof_only(self, wa, db):
        msg_id = wa.photo("SE-01", qa(cube_test_age_days="7", compressive_strength_mpa="17.5"),
                          "cube 7 day 17.5 blk a fdn")
        row = staged(db, msg_id, "qa_qc_staging")
        assert row["lab_slip_photo"] and row["compressive_strength_mpa"] == D("17.50")
        assert len(wa.storage.uploads) == 1

    def test_strength_on_a_slip_without_typed_number_is_refused(self, wa, db):
        before = count(db, "qa_qc_staging")
        wa.photo("SE-01", qa())
        assert count(db, "qa_qc_staging") == before and "type the numbers" in wa.whatsapp.last["body"]
        wa.text("SE-01", "cube 28 day blk a fdn", qa())
        assert count(db, "qa_qc_staging") == before and "not in your message" in wa.whatsapp.last["body"]

    def test_cube_result_without_a_pour_in_the_section_is_refused(self, wa, db):
        before = count(db, "qa_qc_staging")
        wa.text("SE-01", "cube 7 day 20 blk a fl1 slab", qa(section_name="blk a fl1 slab", cube_test_age_days="7",
                                                           compressive_strength_mpa="20"))
        assert "could not find a pour" in wa.whatsapp.last["body"] and count(db, "qa_qc_staging") == before

    def test_slump_and_checklist_entry(self, wa, db):
        parsed = ParsedMessage(intent="QA_QC", qa_qc=ParsedQaQc(
            section_name="blk a fdn", boq_item_code="RCC-FTG-M25", slump_mm="100",
            checklist=[{"item": "Formwork checked", "response": "OK"}, {"item": "Cover blocks", "response": "NOT OK"}]))
        msg_id = wa.text("SE-01", "slump 100 RCC-FTG-M25 blk a fdn, formwork ok, cover blocks not ok", parsed)
        body = wa.whatsapp.last["body"]
        assert "Slump: 100.0 mm" in body and "NOT OK: Cover blocks" in body
        assert staged(db, msg_id, "qa_qc_staging")["itp_checklist_responses"]["Cover blocks"] == "NOT OK"


class TestPourRegistrationFromStream1:
    def test_confirming_structural_concrete_creates_pour_and_reminders(self, wa, db):
        text = "blok a foundtion RCC-FTG-M25 2 x 2 x 0.5"
        msg_id = wa.text("SE-01", text, work_done("blok a foundtion", "RCC-FTG-M25", "2", "2", "0.5"))
        staging_id = staged(db, msg_id)["staging_id"]
        assert fetch_one(db, "SELECT 1 FROM public.pour_batches WHERE staging_id = %s", (staging_id,)) is None
        wa.tap("SE-01", button(wa.whatsapp.last, "CNF"))
        pour = fetch_one(db, "SELECT * FROM public.pour_batches WHERE staging_id = %s", (staging_id,))
        assert pour["pour_date"] == date(2026, 12, 10) and pour["boq_item_code"] == "RCC-FTG-M25"
        reminders = fetch_all(db, "SELECT test_age_days, due_date FROM public.cube_test_reminders "
                                  "WHERE pour_batch_id = %s ORDER BY 1", (pour["pour_batch_id"],))
        assert [(r["test_age_days"], r["due_date"]) for r in reminders] == [(7, date(2026, 12, 17)),
                                                                           (28, date(2027, 1, 7))]
        assert staged(db, msg_id)["pour_batch_id"] == pour["pour_batch_id"]

    def test_non_structural_work_gets_no_pour(self, wa, db):
        before = count(db, "pour_batches")
        wa.text("SE-01", "blok a foundtion EW-BKF-01 10 x 5 x 0.5", work_done("blok a foundtion", "EW-BKF-01", "10", "5", "0.5"))
        wa.tap("SE-01", button(wa.whatsapp.last, "CNF"))
        assert count(db, "pour_batches") == before
