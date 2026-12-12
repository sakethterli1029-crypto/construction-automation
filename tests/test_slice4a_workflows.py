"""Slice 4A verification (database-backed): the Phase 2 cube lock, 3-way invoice match and approval,
subcontractor settlement, EoT dossier, RA bill sign-off and voucher export, all on the seeded sandboxes.

Every test runs inside the rolled-back `conn` fixture, so nothing persists. Money and quantity
assertions are exact Decimal literals; the arithmetic is shown beside each.
"""
import csv
import io
import json
from datetime import date, datetime
from decimal import Decimal
from xml.etree import ElementTree as ET

import psycopg
import pytest

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import IST
from app.engine.errors import (
    ApprovalLimitExceededError, ApprovalNotAuthorizedError, MeterRollbackError, MismatchUnresolvedError,
)
from app.engine.measurement import billable_qty_by_item
from app.models.stream1_work_done import WorkDoneStaging
from app.models.stream7_qaqc import QaQcStaging
from app.services import qaqc_lock
from app.services.accounting_export import accounting_voucher_export_payload, collect_vouchers
from app.services.eot import build_eot_dossier
from app.services.invoices import approve_vendor_invoice, record_vendor_invoice
from app.services.ledger_rows import cutover_date, rows
from app.services.promotion import approve_machinery_log, approve_qa_qc, approve_work_done
from app.services.ra_bills import director_approve_ra_bill, draft_ra_bill
from app.services.settlement import compute_and_store_settlement
from scripts.generate_fake_project import SBX1, SBX2, USER_IDS, uid

D = Decimal
AS_OF = date(2026, 12, 12)
NOW = datetime(2026, 12, 12, 11, 0, tzinfo=IST)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def confirmed_cube(conn, pour_key, strength, age, user="SE-02", project=SBX2, boq="RCC-SLB-M25",
                   section="SEC-H-FF"):
    """A CONFIRMED (field-side) cube result waiting for office approval."""
    staging = QaQcStaging(
        project_id=project, submitted_by_user_id=USER_IDS[user], section_name="typed", section_id=section,
        boq_item_code=boq, pour_batch_id=uid(f"pour:{project}:{pour_key}"), cube_test_age_days=age,
        compressive_strength_mpa=D(strength), timestamp=NOW, entry_confirmation_status="CONFIRMED")
    insert_model(conn, staging)
    return staging.staging_id


def slab_pour(conn):
    """SBX2 pour w02 (RCC-SLB-M25, 16.200 cum) and its eMB row."""
    pour = uid(f"pour:{SBX2}:w02")
    emb = fetch_one(conn, "SELECT * FROM public.emb_entries WHERE pour_batch_id = %s", (pour,))
    assert emb["computed_qty"] == D("16.200")          # 1 x 9.000 x 12.000 x 0.150
    return pour, emb


def billable_slab(conn):
    qty = billable_qty_by_item(rows(conn, "emb_entries", SBX2), AS_OF, after=cutover_date(conn, SBX2))
    return qty["RCC-SLB-M25"]


class FakeStorage:
    def __init__(self):
        self.signed = []

    def signed_url(self, path, expires_in):
        self.signed.append((path, expires_in))
        return f"https://example.invalid/{path}?exp={expires_in}"


# =========================================================================
# Phase 2 pour & cube-test lock
# =========================================================================
class TestCubeLock:
    def test_seeded_pours_have_day_7_and_day_28_reminders(self, conn):
        pours = fetch_all(conn, "SELECT pour_batch_id FROM public.pour_batches")
        assert len(pours) == 4                     # SBX1 wd09, wd10; SBX2 w01, w02
        for p in pours:
            ages = fetch_all(conn, "SELECT test_age_days FROM public.cube_test_reminders WHERE pour_batch_id = %s "
                                   "ORDER BY 1", (p["pour_batch_id"],))
            assert [a["test_age_days"] for a in ages] == [7, 28]

    def test_failed_28_day_cube_holds_billing_until_director_closes_ncr(self, conn):
        pour, emb = slab_pour(conn)
        assert emb["billing_hold_status"] == "READY"
        assert billable_slab(conn) == D("48.600")      # w01 32.400 + w02 16.200
        gross_before = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF).current_bill_gross_amount

        # 22.00 MPa < 25.00 MPa target at the final (28 day) age -> FAIL
        check = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "22.00", 28))
        assert check.pass_fail_status == "FAIL" and check.ncr_id and not check.ncr_closure_signoff
        assert check.target_characteristic_strength_mpa == D("25.00")
        assert fetch_one(conn, "SELECT billing_hold_status FROM public.emb_entries WHERE emb_entry_id = %s",
                         (emb["emb_entry_id"],))["billing_hold_status"] == "HOLD_BILLING"
        assert billable_slab(conn) == D("32.400")      # the held 16.200 cum drops out of billing

        # excluded from the RA bill: 16.200 cum x 7,900.00 = 127,980.00 less gross
        held_bill = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        assert gross_before - held_bill.current_bill_gross_amount == D("127980.00")

        # only a Director may close the NCR
        for role in ("ADM-01", "BE-01", "SE-02"):
            with pytest.raises(ApprovalNotAuthorizedError):
                qaqc_lock.close_ncr(conn, USER_IDS[role], SBX2, check.ncr_id)
        assert billable_slab(conn) == D("32.400")
        assert qaqc_lock.close_ncr(conn, USER_IDS["DIR-01"], SBX2, check.ncr_id) == 1
        assert billable_slab(conn) == D("48.600")
        released = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        assert released.current_bill_gross_amount == gross_before
        # closing twice changes nothing
        assert qaqc_lock.close_ncr(conn, USER_IDS["DIR-01"], SBX2, check.ncr_id) == 0

    def test_seven_day_low_result_flags_but_never_holds(self, conn):
        pour, emb = slab_pour(conn)
        check = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "10.00", 7))
        assert check.pass_fail_status == "PASS" and check.early_age_low_flag and check.ncr_id is None
        assert fetch_one(conn, "SELECT billing_hold_status FROM public.emb_entries WHERE emb_entry_id = %s",
                         (emb["emb_entry_id"],))["billing_hold_status"] == "READY"

    def test_passing_28_day_result_records_and_marks_reminder(self, conn):
        approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "30.50", 28))
        assert fetch_one(conn, "SELECT reminder_status FROM public.cube_test_reminders WHERE pour_batch_id = %s "
                               "AND test_age_days = 28", (uid(f"pour:{SBX2}:w02"),))["reminder_status"] \
            == "RESULT_RECORDED"
        assert billable_slab(conn) == D("48.600")

    def test_second_open_ncr_keeps_the_hold_when_one_is_closed(self, conn):
        pour, _ = slab_pour(conn)
        first = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "21.00", 28))
        second = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "20.00", 28))
        assert first.ncr_id != second.ncr_id
        assert qaqc_lock.close_ncr(conn, USER_IDS["DIR-01"], SBX2, first.ncr_id) == 0      # second still open
        assert billable_slab(conn) == D("32.400")
        assert qaqc_lock.close_ncr(conn, USER_IDS["DIR-01"], SBX2, second.ncr_id) == 1
        assert billable_slab(conn) == D("48.600")

    def test_structural_confirm_registers_pour_and_later_emb_is_born_on_hold(self, conn):
        """A confirmed RCC entry gets its pour + Day 7/28 reminders; if that pour fails before the
        eMB is approved, the eMB row is born on HOLD_BILLING."""
        wd = WorkDoneStaging(
            project_id=SBX1, submitted_by_user_id=USER_IDS["SE-01"], section_name="typed", section_id="SEC-A-FDN",
            boq_item_code="RCC-FTG-M25", entry_type="ADD", count_or_raw_qty=D("1"), length_m=D("2.000"),
            breadth_m=D("2.000"), depth_or_height_m=D("0.500"), unit="CUM", timestamp=NOW,
            entry_confirmation_status="CONFIRMED")
        insert_model(conn, wd)
        row = fetch_one(conn, "SELECT * FROM public.work_done_staging WHERE staging_id = %s", (wd.staging_id,))
        pour = qaqc_lock.register_pour_if_structural(conn, row)
        assert pour == qaqc_lock.pour_batch_id_for(wd.staging_id)
        assert qaqc_lock.register_pour_if_structural(conn, row) == pour            # replay: still one pour
        reminders = fetch_all(conn, "SELECT test_age_days, due_date, reminder_status FROM public.cube_test_reminders "
                                    "WHERE pour_batch_id = %s ORDER BY 1", (pour,))
        assert [(r["test_age_days"], r["due_date"], r["reminder_status"]) for r in reminders] == [
            (7, date(2026, 12, 19), "SCHEDULED"), (28, date(2027, 1, 9), "SCHEDULED")]
        assert fetch_one(conn, "SELECT pour_batch_id FROM public.work_done_staging WHERE staging_id = %s",
                         (wd.staging_id,))["pour_batch_id"] == pour

        staging = QaQcStaging(
            project_id=SBX1, submitted_by_user_id=USER_IDS["SE-01"], section_name="typed", section_id="SEC-A-FDN",
            boq_item_code="RCC-FTG-M25", pour_batch_id=pour, cube_test_age_days=28,
            compressive_strength_mpa=D("18.00"), timestamp=NOW, entry_confirmation_status="CONFIRMED")
        insert_model(conn, staging)
        assert approve_qa_qc(conn, USER_IDS["BE-01"], staging.staging_id).pass_fail_status == "FAIL"   # 18.00 < 25.00
        assert approve_work_done(conn, USER_IDS["BE-01"], wd.staging_id).billing_hold_status == "HOLD_BILLING"

    def test_non_structural_and_deduct_entries_get_no_pour(self, conn):
        base = dict(project_id=SBX1, submitted_by_user_id=USER_IDS["SE-01"], section_name="typed",
                    section_id="SEC-A-FDN", count_or_raw_qty=D("1"), length_m=D("2.000"), breadth_m=D("2.000"),
                    depth_or_height_m=D("0.500"), unit="CUM", timestamp=NOW, entry_confirmation_status="CONFIRMED")
        for code, kind in (("PCC-M10-01", "ADD"), ("RCC-FTG-M25", "DEDUCT")):
            wd = WorkDoneStaging(boq_item_code=code, entry_type=kind, **base)
            insert_model(conn, wd)
            row = fetch_one(conn, "SELECT * FROM public.work_done_staging WHERE staging_id = %s", (wd.staging_id,))
            assert qaqc_lock.register_pour_if_structural(conn, row) is None

    def test_database_trigger_refuses_non_director_ncr_closure(self, conn):
        check = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "22.00", 28))
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                conn.execute("UPDATE public.qa_qc_checks SET ncr_closure_signoff = true, "
                             "ncr_closed_by_user_id = %s, ncr_closed_at = now() WHERE ncr_id = %s",
                             (USER_IDS["ADM-01"], check.ncr_id))

    def test_admin_session_cannot_close_ncr_through_rls(self, conn):
        check = approve_qa_qc(conn, USER_IDS["BE-01"], confirmed_cube(conn, "w02", "22.00", 28))
        with acting_as(conn, USER_IDS["ADM-01"]):
            updated = conn.execute("UPDATE public.qa_qc_checks SET ncr_closure_signoff = true, "
                                   "ncr_closed_by_user_id = %s, ncr_closed_at = now() WHERE ncr_id = %s",
                                   (USER_IDS["ADM-01"], check.ncr_id)).rowcount
        assert updated == 0

    def test_due_reminders_are_sent_once(self, conn):
        class Whatsapp:
            def __init__(self):
                self.sent = []

            def send_text(self, to, body):
                self.sent.append((to, body))

        wa = Whatsapp()
        assert qaqc_lock.send_due_cube_reminders(conn, wa, AS_OF) == 1     # SBX1 wd09: poured 5 Dec, Day 7 = 12 Dec
        assert len(wa.sent) == 1 and wa.sent[0][0] == "+919000010004" and "Day 7" in wa.sent[0][1]
        assert qaqc_lock.send_due_cube_reminders(conn, wa, AS_OF) == 0     # idempotent
        assert fetch_one(conn, "SELECT reminder_status FROM public.cube_test_reminders WHERE pour_batch_id = %s "
                               "AND test_age_days = 7", (uid(f"pour:{SBX1}:wd09"),))["reminder_status"] == "SENT"


# =========================================================================
# Machinery meter
# =========================================================================
class TestMeter:
    def test_database_rejects_rolled_back_meter(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("""INSERT INTO public.machinery_log_staging
                (project_id, submitted_by_user_id, log_date, asset_id, section_name, start_meter_reading,
                 end_meter_reading, "timestamp") VALUES (%s, %s, %s, 'AST-EXC-01', 'x', 1020.00, 1010.00, %s)""",
                         (SBX1, USER_IDS["OP-01"], date(2026, 12, 11), NOW))

    def test_log_that_starts_below_last_confirmed_end_cannot_be_approved(self, conn):
        # the seeded excavator's last confirmed log ended at 1016.50; this one claims to start at 1000.00
        conn.execute("""INSERT INTO public.machinery_log_staging
            (staging_id, project_id, submitted_by_user_id, log_date, asset_id, section_name, section_id,
             start_meter_reading, end_meter_reading, diesel_issued_liters, "timestamp", entry_confirmation_status)
            VALUES (%s, %s, %s, %s, 'AST-EXC-01', 'x', 'SEC-A-FDN', 1000.00, 1004.00, 48, %s, 'CONFIRMED')""",
                     (uid("rollback"), SBX1, USER_IDS["OP-01"], date(2026, 12, 11), NOW))
        with pytest.raises(MeterRollbackError):
            approve_machinery_log(conn, USER_IDS["BE-01"], uid("rollback"))

    def test_approval_records_fuel_metrics_and_anomaly(self, conn):
        conn.execute("""INSERT INTO public.machinery_log_staging
            (staging_id, project_id, submitted_by_user_id, log_date, asset_id, section_name, section_id,
             start_meter_reading, end_meter_reading, diesel_issued_liters, "timestamp", entry_confirmation_status)
            VALUES (%s, %s, %s, %s, 'AST-EXC-01', 'x', 'SEC-A-FDN', 1016.50, 1021.00, 90, %s, 'CONFIRMED')""",
                     (uid("fuel"), SBX1, USER_IDS["OP-01"], date(2026, 12, 11), NOW))
        # seeded m04 (1016.50 -> 1021.00) is only PENDING, so continuity holds against the ledger's last end
        log = approve_machinery_log(conn, USER_IDS["BE-01"], uid("fuel"))
        assert log.fuel_liters_per_hour == D("20.00")      # 90 L / 4.50 h
        assert log.fuel_anomaly_flag is True               # standard is 12.00 L/h

    def test_seeded_fuel_metrics(self, conn):
        normal = fetch_one(conn, "SELECT * FROM public.machinery_logs WHERE staging_id = %s", (uid(f"mlog:{SBX1}:m01"),))
        assert normal["fuel_liters_per_hour"] == D("12.00") and normal["fuel_anomaly_flag"] is False   # 78 / 6.50
        tipper = fetch_one(conn, "SELECT * FROM public.machinery_logs WHERE staging_id = %s", (uid(f"mlog:{SBX1}:t01"),))
        assert tipper["fuel_km_per_liter"] == D("3.53") and tipper["fuel_liters_per_hour"] is None   # 120 km / 34 L


# =========================================================================
# Vendor invoices: 3-way match and approval
# =========================================================================
def material_invoice(conn, number, challan="SCT/2611/0448", qty="200", rate="395.00", **kw):
    return record_vendor_invoice(
        conn, USER_IDS["BE-01"], SBX1, "V-001", number, "MATERIAL", date(2026, 12, 8),
        D(qty) * D(rate), (D(qty) * D(rate) * D("0.18")).quantize(D("0.01")), po_number="PO-SBX1-001",
        challan_no=challan, material_code="M-OPC53", invoice_qty=D(qty), vendor_quote_rates=D(rate), **kw)


class TestThreeWayMatch:
    def test_matched_invoice(self, conn):
        inv = material_invoice(conn, "T-OK")          # challan 0448 delivered 10 MT = 200 bags
        assert inv.three_way_match_status == "MATCHED"
        assert inv.gst_180_day_itc_due_date == date(2027, 6, 6)    # 8 Dec 2026 + 180 days

    def test_quantity_mismatch(self, conn):
        inv = material_invoice(conn, "T-QTY", qty="220")
        assert inv.three_way_match_status == "QTY_MISMATCH"
        assert inv.match_detail["qty_delta"] == "20.000" and "INVOICE_QTY_DIFFERS_FROM_CHALLAN" in inv.match_detail["reasons"]

    def test_rate_mismatch(self, conn):
        inv = material_invoice(conn, "T-RATE", rate="400.00")
        assert inv.three_way_match_status == "RATE_MISMATCH"
        assert inv.match_detail["rate_delta"] == "5.00"            # 400.00 invoiced vs 395.00 on the PO

    def test_challan_without_receipt_is_a_quantity_mismatch(self, conn):
        inv = material_invoice(conn, "T-NOCH", challan="NO/SUCH/1")
        assert inv.three_way_match_status == "QTY_MISMATCH"
        assert "NO_RECEIPT_FOR_CHALLAN" in inv.match_detail["reasons"]

    def test_mismatch_pauses_approval_until_resolution_note(self, conn):
        inv = material_invoice(conn, "T-PAUSE", qty="220")
        with pytest.raises(MismatchUnresolvedError):
            approve_vendor_invoice(conn, USER_IDS["BE-01"], inv.vendor_invoice_id)
        with pytest.raises(MismatchUnresolvedError):
            approve_vendor_invoice(conn, USER_IDS["BE-01"], inv.vendor_invoice_id, "   ")
        assert fetch_one(conn, "SELECT invoice_approval_status FROM public.vendor_invoices WHERE vendor_invoice_id = %s",
                         (inv.vendor_invoice_id,))["invoice_approval_status"] == "PENDING"
        row = approve_vendor_invoice(conn, USER_IDS["BE-01"], inv.vendor_invoice_id,
                                     "20 bags short-delivered; vendor credit note CN-77 raised")
        assert row["invoice_approval_status"] == "APPROVED" and row["resolution_note"].startswith("20 bags")

    def test_matched_invoice_approves_without_note(self, conn):
        row = approve_vendor_invoice(conn, USER_IDS["BE-01"], material_invoice(conn, "T-APP").vendor_invoice_id)
        assert row["invoice_approval_status"] == "APPROVED" and row["approved_by_user_id"] == USER_IDS["BE-01"]

    def test_approval_authority_matrix(self, conn):
        big = record_vendor_invoice(conn, USER_IDS["BE-01"], SBX1, "V-002", "T-BIG", "SUBCONTRACTOR",
                                    date(2026, 12, 8), D("300000.00"), D("54000.00"), subcontractor_id="SC-02")
        with pytest.raises(ApprovalNotAuthorizedError):
            approve_vendor_invoice(conn, USER_IDS["SE-01"], big.vendor_invoice_id)
        with pytest.raises(ApprovalLimitExceededError):    # 354,000.00 > Billing Engineer cap 200,000.00
            approve_vendor_invoice(conn, USER_IDS["BE-01"], big.vendor_invoice_id)
        assert approve_vendor_invoice(conn, USER_IDS["ADM-01"], big.vendor_invoice_id)["invoice_approval_status"] \
            == "APPROVED"                                  # Admin cap 500,000.00

    def test_rental_invoice_routes_without_a_challan(self, conn):
        # the seeded tipper invoice already bills the 3 logged days: re-billing them is an over-bill
        again = record_vendor_invoice(conn, USER_IDS["BE-01"], SBX1, "V-005", "T-RENT-DUP", "RENTAL",
                                      date(2026, 12, 8), D("19500.00"), D("3510.00"), asset_id="AST-TIP-01",
                                      invoice_qty=D("3"), vendor_quote_rates=D("6500.00"))
        assert again.three_way_match_status == "QTY_MISMATCH" and again.challan_no is None
        conn.execute("UPDATE public.vendor_invoices SET invoice_approval_status = 'REJECTED' "
                     "WHERE vendor_invoice_no = 'INV-RENT-TIP-11'")
        conn.execute("UPDATE public.vendor_invoices SET invoice_approval_status = 'REJECTED' "
                     "WHERE vendor_invoice_no = 'T-RENT-DUP'")
        ok = record_vendor_invoice(conn, USER_IDS["BE-01"], SBX1, "V-005", "T-RENT-OK", "RENTAL", date(2026, 12, 8),
                                   D("19500.00"), D("3510.00"), asset_id="AST-TIP-01", invoice_qty=D("3"),
                                   vendor_quote_rates=D("6500.00"))
        assert ok.three_way_match_status == "MATCHED"      # 3 days x 6,500.00; no challan, no false failure

    @pytest.mark.parametrize("category, extra", [("SUBCONTRACTOR", {"subcontractor_id": "SC-02"}), ("SERVICE", {})])
    def test_non_material_invoices_have_no_match_and_no_challan_failure(self, conn, category, extra):
        inv = record_vendor_invoice(conn, USER_IDS["BE-01"], SBX1, "V-002", f"T-{category}", category,
                                    date(2026, 12, 8), D("50000.00"), D("9000.00"), **extra)
        assert inv.three_way_match_status is None and inv.po_number is None and inv.challan_no is None
        assert inv.gst_180_day_itc_due_date == date(2027, 6, 6)
        assert approve_vendor_invoice(conn, USER_IDS["BE-01"], inv.vendor_invoice_id)["invoice_approval_status"] \
            == "APPROVED"

    def test_duplicate_vendor_invoice_number_blocked(self, conn):
        with pytest.raises(psycopg.errors.UniqueViolation):
            with conn.transaction():
                material_invoice(conn, "INV-SCT-1101")

    def test_seeded_statuses(self, conn):
        statuses = {r["vendor_invoice_no"]: r["three_way_match_status"] for r in fetch_all(
            conn, "SELECT vendor_invoice_no, three_way_match_status FROM public.vendor_invoices")}
        assert statuses == {
            "INV-SCT-1101": "MATCHED", "INV-SCT-1108": "QTY_MISMATCH", "INV-SAM-0311": "RATE_MISMATCH",
            "INV-RENT-TIP-11": "MATCHED", "INV-SSS-BB-01": None, "INV-SCT-1004": "MATCHED",
            "INV-RENT-JCB-10": "QTY_MISMATCH", "INV-LAB-2611": None}


# =========================================================================
# Subcontractor settlement
# =========================================================================
class TestSettlement:
    def test_settlement_amounts_and_headcount_variance(self, conn):
        s = compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)
        # 24 x 7.200 x 0.450 = 77.760 sqm of shuttering at the 260.00 piece rate
        assert s.verified_work_qty == D("77.760")
        assert s.gross_payable == D("20217.60")            # 77.760 x 260.00
        assert s.advance_deducted == D("2021.76")          # 10% of gross, within the 50,000.00 advance paid
        assert s.net_payable == D("18195.84")              # 20,217.60 - 2,021.76
        assert s.muster_vs_allocated_headcount_variance == 2     # mustered 12, allocated to WBS 10

    def test_second_run_pays_nothing_twice(self, conn):
        compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)
        again = compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)
        assert again.gross_payable == D("0.00") and again.net_payable == D("0.00")
        assert fetch_one(conn, "SELECT count(*) AS n FROM public.subcontractor_settlement_lines")["n"] == 1

    def test_payable_is_capped_by_what_the_client_can_be_billed(self, conn):
        conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'HOLD_BILLING' WHERE emb_entry_id = %s",
                     (uid(f"emb:{SBX1}:wd07"),))
        s = compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)
        assert s.verified_work_qty == D("0.000") and s.gross_payable == D("0.00") and s.advance_deducted == D("0.00")

    def test_hold_after_payment_is_recovered_as_a_negative_line(self, conn):
        compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)
        conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'HOLD_BILLING' WHERE emb_entry_id = %s",
                     (uid(f"emb:{SBX1}:wd07"),))
        s = compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)
        assert s.verified_work_qty == D("-77.760") and s.gross_payable == D("-20217.60")
        assert s.advance_deducted == D("0.00") and s.net_payable == D("-20217.60")

    def test_no_advance_means_full_net_payable(self, conn):
        s = compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX1, "SC-02", date(2026, 11, 1), AS_OF)
        assert s.gross_payable == D("36575.00")            # 3.850 t x 9,500.00
        assert s.advance_deducted == D("0.00") and s.net_payable == D("36575.00")
        assert s.muster_vs_allocated_headcount_variance == 0

    def test_cutover_project_advance_is_opening_plus_paid(self, conn):
        # SBX2 / SC-02: opening 50,000.00 at cutover + 25,000.00 paid on 10 Oct; steel entry w05 = 2.150 t
        s = compute_and_store_settlement(conn, USER_IDS["BE-01"], SBX2, "SC-02", date(2026, 10, 1), AS_OF)
        assert s.gross_payable == D("19350.00")            # 2.150 x 9,000.00
        assert s.advance_deducted == D("1935.00")          # 10% of gross
        assert s.net_payable == D("17415.00")

    def test_field_role_cannot_create_a_settlement(self, conn):
        with pytest.raises(psycopg.Error):
            with conn.transaction():
                compute_and_store_settlement(conn, USER_IDS["SE-01"], SBX1, "SC-01", date(2026, 11, 1), AS_OF)


# =========================================================================
# EoT dossier
# =========================================================================
class TestEot:
    def test_only_client_and_weather_delay_is_excused(self, conn):
        storage = FakeStorage()
        d = build_eot_dossier(conn, storage, USER_IDS["BE-01"], SBX2, date(2026, 11, 1), date(2026, 11, 30))
        # hA drawing delay 8.00 h (rain hB 12:00-15:00 overlaps it: counted once) + hD 2.50 h + hE 5.00 h
        assert d["total_excused_hours"] == D("15.50")
        assert d["total_excused_delay_days"] == D("1.94")          # 15.50 / 8 = 1.9375
        assert d["excluded_hindrance_ids"] == [str(uid(f"hindrance:{SBX2}:hC"))]    # vendor shortage
        assert len(d["affected_wbs"]) == 1
        bundle_ids = {e["hindrance_id"] for e in d["timestamped_evidence_bundle"]}
        assert str(uid(f"hindrance:{SBX2}:hC")) not in bundle_ids and str(uid(f"hindrance:{SBX2}:hA")) in bundle_ids
        assert all(e["photo_signed_url"].startswith("https://") for e in d["timestamped_evidence_bundle"])
        assert all(exp == 900 for _, exp in storage.signed)        # short-lived URLs only

    def test_variation_register_lists_unsigned_vo(self, conn):
        d = build_eot_dossier(conn, None, USER_IDS["BE-01"], SBX2, date(2026, 11, 1), date(2026, 11, 30))
        (vo,) = d["variation_order_register"]
        assert vo["executed_qty"] == D("6.000") and vo["unit"] == "SQM" and vo["variation_order_signed_rate"] is None
        assert vo["supporting_instruction_ref"] == "SI/MUN/2026/017"

    def test_period_filter(self, conn):
        d = build_eot_dossier(conn, None, USER_IDS["BE-01"], SBX1, date(2026, 11, 1), date(2026, 12, 12))
        # rain 3.50 h + client drawing delay 8.00 h + client extra 6.00 h = 17.50 h; contractor shortage excluded
        assert d["total_excused_hours"] == D("17.50") and d["total_excused_delay_days"] == D("2.19")
        d = build_eot_dossier(conn, None, USER_IDS["BE-01"], SBX1, date(2026, 12, 2), date(2026, 12, 12))
        assert d["total_excused_hours"] == D("6.00")               # only the client extra (12-07)


# =========================================================================
# RA bill sign-off and voucher export
# =========================================================================
class TestRaBillAndVouchers:
    def test_ra_bill_needs_director_before_client_submission(self, conn):
        bill = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        assert bill.ra_bill_approval_status == "DRAFT" and bill.ra_bill_no == "RA-01"
        for role in ("ADM-01", "BE-01"):
            with pytest.raises(ApprovalNotAuthorizedError):
                director_approve_ra_bill(conn, USER_IDS[role], SBX2, "RA-01")
        # even a direct database attempt by an office role is refused by the trigger
        with pytest.raises(psycopg.Error):
            with conn.transaction(), acting_as(conn, USER_IDS["BE-01"]):
                conn.execute("UPDATE public.ra_bills SET ra_bill_approval_status = 'DIRECTOR_APPROVED', "
                             "approved_by_user_id = %s, approved_at = now() WHERE ra_bill_no = 'RA-01'",
                             (USER_IDS["BE-01"],))
        director_approve_ra_bill(conn, USER_IDS["DIR-01"], SBX2, "RA-01")
        assert fetch_one(conn, "SELECT ra_bill_approval_status FROM public.ra_bills WHERE ra_bill_no = 'RA-01'"
                         )["ra_bill_approval_status"] == "DIRECTOR_APPROVED"

    def test_second_bill_bills_only_the_increment(self, conn):
        first = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        director_approve_ra_bill(conn, USER_IDS["DIR-01"], SBX2, first.ra_bill_no)
        second = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        assert second.current_bill_gross_amount == D("0.00")       # nothing new since RA-01; opening not re-billed
        assert second.cumulative_billed_amount == first.cumulative_billed_amount

    def test_purchase_and_petty_cash_vouchers(self, conn):
        vouchers = collect_vouchers(conn, SBX1, date(2026, 11, 1), date(2026, 12, 31))
        (purchase,) = [v for v in vouchers if v.voucher_type == "Purchase"]
        assert purchase.voucher_no == "INV-SCT-1101" and purchase.party == "Sandbox Cement Traders"
        assert [(ln.dr, ln.cr) for ln in purchase.lines] == [
            (D("158000.00"), D("0.00")),        # 400 bags x 395.00 taxable value
            (D("28440.00"), D("0.00")),         # 18% GST
            (D("0.00"), D("186440.00"))]        # payable to the vendor
        petty = [v for v in vouchers if v.voucher_type == "Payment"]
        assert sorted(v.lines[0].dr for v in petty) == [D("2400.00"), D("6800.00")]
        for v in vouchers:
            assert sum(ln.dr for ln in v.lines) == sum(ln.cr for ln in v.lines)

    def test_sales_voucher_matches_director_approved_bill_to_the_paisa(self, conn):
        bill = draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        director_approve_ra_bill(conn, USER_IDS["DIR-01"], SBX2, bill.ra_bill_no)
        (sales,) = [v for v in collect_vouchers(conn, SBX2, date(2026, 12, 1), date(2026, 12, 31))
                    if v.voucher_type == "Sales"]
        by_ledger = {ln.ledger: ln for ln in sales.lines}
        assert by_ledger["Sandbox Municipal Corporation"].dr == bill.net_receivable_amount
        assert by_ledger["Contract Work Revenue"].cr == bill.current_bill_gross_amount
        assert by_ledger["Output GST"].cr == bill.gst_payable
        assert by_ledger["TDS Receivable - Income Tax"].dr == bill.it_tds_deduction
        assert by_ledger["TDS Receivable - GST"].dr == bill.gst_tds_deduction
        assert by_ledger["BOCW Labour Cess"].dr == bill.bocw_cess_deduction
        assert sum(ln.dr for ln in sales.lines) == sum(ln.cr for ln in sales.lines)

    def test_draft_ra_bill_is_not_exported(self, conn):
        draft_ra_bill(conn, USER_IDS["BE-01"], SBX2, AS_OF)
        assert not [v for v in collect_vouchers(conn, SBX2, date(2026, 12, 1), date(2026, 12, 31))
                    if v.voucher_type == "Sales"]

    def test_csv_json_and_tally_payloads(self, conn):
        args = (conn, SBX1, date(2026, 11, 1), date(2026, 12, 31))
        csv_rows = list(csv.DictReader(io.StringIO(accounting_voucher_export_payload(*args, fmt="csv"))))
        purchase = [r for r in csv_rows if r["voucher_type"] == "Purchase"]
        assert [(r["ledger"], r["debit"], r["credit"]) for r in purchase] == [
            ("Purchases - Materials", "158000.00", "0.00"), ("Input GST", "28440.00", "0.00"),
            ("Sandbox Cement Traders", "0.00", "186440.00")]
        assert sum(D(r["debit"]) for r in csv_rows) == sum(D(r["credit"]) for r in csv_rows)

        data = json.loads(accounting_voucher_export_payload(*args, fmt="json"))
        assert {v["voucher_type"] for v in data} == {"Purchase", "Payment"}
        assert all(sum(D(ln["debit"]) for ln in v["lines"]) == sum(D(ln["credit"]) for ln in v["lines"]) for v in data)

        root = ET.fromstring(accounting_voucher_export_payload(*args, fmt="tally_xml"))
        vouchers = root.findall(".//VOUCHER")
        assert len(vouchers) == len(data)
        first = next(v for v in vouchers if v.find("VOUCHERNUMBER").text == "INV-SCT-1101")
        entries = {e.find("LEDGERNAME").text: (e.find("ISDEEMEDPOSITIVE").text, e.find("AMOUNT").text)
                   for e in first.findall("ALLLEDGERENTRIES.LIST")}
        assert entries["Input GST"] == ("Yes", "-28440.00")        # Tally: debit = negative, deemed positive
        assert entries["Sandbox Cement Traders"] == ("No", "186440.00")
        assert first.find("DATE").text == "20261124"

    def test_unknown_format_refused(self, conn):
        with pytest.raises(Exception):
            accounting_voucher_export_payload(conn, SBX1, date(2026, 11, 1), date(2026, 12, 31), fmt="pdf")


# =========================================================================
# Field-role locks on the new tables
# =========================================================================
class TestNewTableLocks:
    @pytest.mark.parametrize("table, columns, values", [
        ("attendance_staging",
         "project_id, submitted_by_user_id, attendance_date, employment_type, trade, morning_muster_headcount, "
         "wbs_allocated_headcount, shift_hours, section_name, \"timestamp\"",
         "'PRJ-SBX-1', '{user}', '2026-12-10', 'IN_HOUSE_DAILY_WAGE', 'MASON', 5, 5, 8, 'x', now()"),
        ("machinery_log_staging",
         "project_id, submitted_by_user_id, log_date, asset_id, section_name, start_meter_reading, "
         "end_meter_reading, \"timestamp\"",
         "'PRJ-SBX-1', '{user}', '2026-12-10', 'AST-EXC-01', 'x', 1030, 1031, now()"),
        ("site_indent_staging",
         "project_id, submitted_by_user_id, material_code, qty_needed, unit, required_by_date, section_name, "
         "\"timestamp\"", "'PRJ-SBX-1', '{user}', 'M-OPC53', 5, 'BAGS', '2026-12-20', 'x', now()"),
        ("hindrance_staging",
         "project_id, submitted_by_user_id, section_name, hindrance_or_variation_type, responsibility_party, "
         "start_time, end_time, downtime_hours, description_text, \"timestamp\"",
         "'PRJ-SBX-1', '{user}', 'x', 'rain', 'WEATHER', now(), now(), 0, 'rain', now()"),
        ("qa_qc_staging",
         "project_id, submitted_by_user_id, section_name, slump_mm, \"timestamp\"",
         "'PRJ-SBX-1', '{user}', 'x', 100, now()"),
    ])
    def test_field_role_can_insert_pending_only(self, conn, table, columns, values):
        user = str(USER_IDS["SE-01"])
        with acting_as(conn, USER_IDS["SE-01"]):
            conn.execute(f"INSERT INTO public.{table} ({columns}) VALUES ({values.format(user=user)})")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction(), acting_as(conn, USER_IDS["SE-01"]):
                conn.execute(f"INSERT INTO public.{table} ({columns}, entry_confirmation_status) "
                             f"VALUES ({values.format(user=user)}, 'CONFIRMED')")

    @pytest.mark.parametrize("table", ["qa_qc_checks", "vendor_invoices", "variation_orders", "attendance_register",
                                       "machinery_logs", "site_indents", "hindrance_log", "ra_bills",
                                       "subcontractor_settlements", "treasury_transactions", "bank_instruments",
                                       "subcontractor_advances", "site_petty_cash_expenses"])
    def test_field_roles_cannot_update_or_delete_new_ledgers(self, conn, table):
        with acting_as(conn, USER_IDS["SE-01"]):
            assert conn.execute(f"UPDATE public.{table} SET project_id = project_id").rowcount == 0
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with conn.transaction():
                    conn.execute(f"DELETE FROM public.{table}")

    def test_only_director_can_sign_a_variation_order_rate(self, conn):
        vo = fetch_one(conn, "SELECT variation_order_id FROM public.variation_orders WHERE project_id = %s", (SBX1,))
        sign = ("UPDATE public.variation_orders SET variation_order_signed_rate = 640.00, signed_by_user_id = %s, "
                "signed_at = now() WHERE variation_order_id = %s")
        with acting_as(conn, USER_IDS["ADM-01"]):
            assert conn.execute(sign, (USER_IDS["ADM-01"], vo["variation_order_id"])).rowcount == 0
        with acting_as(conn, USER_IDS["DIR-01"]):
            assert conn.execute(sign, (USER_IDS["DIR-01"], vo["variation_order_id"])).rowcount == 1

    def test_users_cannot_see_the_other_projects_new_rows(self, conn):
        with acting_as(conn, USER_IDS["SE-01"]):
            assert {r[0] for r in conn.execute("SELECT DISTINCT project_id FROM public.hindrance_log").fetchall()} \
                == {SBX1}
