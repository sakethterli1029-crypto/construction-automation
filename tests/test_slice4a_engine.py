"""Slice 4A deterministic engine parity (no database).

Every expected value is an exact Decimal literal with its arithmetic in a comment.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.engine.decimal_utils import IST
from app.engine.engineering import theoretical_steel_weight_kg, validate_bbs_weight
from app.engine.eot import downtime_hours, excused_delay
from app.engine.errors import (
    ApprovalLimitExceededError, ApprovalNotAuthorizedError, BbsWeightMismatchError, EngineError,
    MeterRollbackError, MismatchUnresolvedError, UnbalancedVoucherError,
)
from app.engine.fuel import fuel_efficiency, meter_continuity
from app.engine.invoice_match import (
    check_invoice_approval, gst_180_day_itc_due_date, match_material_invoice, match_rental_invoice,
    rental_billable_units, requires_match,
)
from app.engine.qaqc import cube_reminder_dates, cube_result_status, requires_pour_batch
from app.engine.settlement import compute_settlement, headcount_variance, subcontractor_net_qty_by_item
from app.engine.vouchers import petty_cash_voucher, purchase_voucher, sales_voucher, settlement_voucher

D = Decimal


def at(day, hh, mm=0, month=12, year=2026):
    return datetime(year, month, day, hh, mm, tzinfo=IST)


# =========================================================================
# Stream #4: meter + fuel
# =========================================================================
class TestMeter:
    def test_rolled_back_meter_reading_is_rejected(self):
        with pytest.raises(MeterRollbackError):
            fuel_efficiency("HOURS", D("1250.50"), D("1250.40"), D("10"), standard_fuel_liters_per_hour=D("3.5"))

    def test_rolled_back_km_meter_is_rejected(self):
        with pytest.raises(MeterRollbackError):
            fuel_efficiency("KM", D("45000"), D("44999.99"), D("10"), standard_km_per_liter=D("4.5"))

    def test_new_log_cannot_start_below_previous_end(self):
        with pytest.raises(MeterRollbackError):
            meter_continuity(D("1258.00"), D("1257.90"))

    def test_continuity_returns_unlogged_gap(self):
        assert meter_continuity(D("1258.00"), D("1258.00")) == D("0.00")
        assert meter_continuity(D("1258.00"), D("1260.50")) == D("2.50")     # 1260.50 - 1258.00
        assert meter_continuity(None, D("10")) == D("0")

    def test_excavator_hours_burn_flagged_over_standard_plus_tolerance(self):
        # delta 1258.00 - 1249.50 = 8.50 h ; 34.000 L / 8.50 = 4.00 L/h
        # standard 3.500 + 10% = 3.850 -> 4.00 > 3.85 -> anomaly
        r = fuel_efficiency("HOURS", D("1249.50"), D("1258.00"), D("34.000"), standard_fuel_liters_per_hour=D("3.500"))
        assert (r.meter_delta, r.fuel_liters_per_hour, r.fuel_anomaly_flag) == (D("8.50"), D("4.00"), True)

    def test_excavator_hours_burn_within_tolerance(self):
        # 8.50 h, 29.750 L -> 3.50 L/h = standard -> no anomaly
        r = fuel_efficiency("HOURS", D("1249.50"), D("1258.00"), D("29.750"), standard_fuel_liters_per_hour=D("3.500"))
        assert (r.fuel_liters_per_hour, r.fuel_anomaly_flag) == (D("3.50"), False)

    def test_tipper_km_per_litre_flagged_below_standard_minus_tolerance(self):
        # 45120.00 - 45000.00 = 120.00 km ; 120.00 / 30.000 L = 4.00 km/L ; standard 4.500 - 10% = 4.050 -> anomaly
        r = fuel_efficiency("KM", D("45000.00"), D("45120.00"), D("30.000"), standard_km_per_liter=D("4.500"))
        assert (r.meter_delta, r.fuel_km_per_liter, r.fuel_anomaly_flag) == (D("120.00"), D("4.00"), True)


# =========================================================================
# Stream #7: cube lock decision, reminders
# =========================================================================
class TestCubeLock:
    def test_28_day_below_target_fails_and_holds_billing(self):
        r = cube_result_status(D("24.90"), D("25.00"), 28, [7, 28])
        assert (r.pass_fail_status, r.holds_billing, r.is_final_age, r.shortfall_mpa) == (
            "FAIL", True, True, D("0.10"))                                     # 25.00 - 24.90

    def test_28_day_at_target_passes(self):
        r = cube_result_status(D("25.00"), D("25.00"), 28, [7, 28])
        assert (r.pass_fail_status, r.holds_billing, r.shortfall_mpa) == ("PASS", False, D("0.00"))

    def test_7_day_result_below_target_never_holds_billing(self):
        # 65% of 25.00 = 16.25 ; 12.00 < 16.25 -> informational flag only
        r = cube_result_status(D("12.00"), D("25.00"), 7, [7, 28])
        assert (r.pass_fail_status, r.holds_billing, r.early_age_low_flag, r.is_final_age) == (
            "PASS", False, True, False)

    def test_7_day_normal_gain_is_not_flagged(self):
        # 17.00 >= 16.25
        r = cube_result_status(D("17.00"), D("25.00"), 7, [7, 28])
        assert (r.holds_billing, r.early_age_low_flag) == (False, False)

    def test_retest_after_final_age_counts_as_final(self):
        assert cube_result_status(D("20.00"), D("25.00"), 56, [7, 28]).holds_billing is True

    def test_reminder_dates_day_7_and_day_28(self):
        # 2026-12-10 + 7d = 2026-12-17 ; + 28d = 2027-01-07
        assert cube_reminder_dates(date(2026, 12, 10), [7, 28]) == ((7, date(2026, 12, 17)), (28, date(2027, 1, 7)))

    @pytest.mark.parametrize("bad", [[], [28, 7], [7, 7], [0, 28], [7.0, 28]])
    def test_bad_intervals_rejected(self, bad):
        with pytest.raises(EngineError):
            cube_reminder_dates(date(2026, 12, 10), bad)

    def test_float_strength_rejected(self):
        with pytest.raises(TypeError):
            cube_result_status(24.9, D("25.00"), 28, [7, 28])

    def test_only_rcc_items_get_pour_batches(self):
        assert requires_pour_batch("RCC-SLB-M25") and not requires_pour_batch("PCC-M10-01")


# =========================================================================
# 3-way invoice match
# =========================================================================
class TestThreeWayMatch:
    RATE = D("380.00")

    def mat(self, qty="100.000", rate="380.00", amount="38000.00", received="100.000", po_qty="150.000",
            prior="0.000"):
        return match_material_invoice(D(qty), D(rate), D(amount), D(received), self.RATE, D(po_qty), D(prior))

    def test_matched(self):
        r = self.mat()                                    # 100.000 x 380.00 = 38000.00
        assert (r.three_way_match_status, r.qty_delta, r.rate_delta, r.amount_delta, r.reasons) == (
            "MATCHED", D("0.000"), D("0.00"), D("0.00"), ())

    def test_qty_mismatch_invoice_below_challan(self):
        r = self.mat(qty="98.000", amount="37240.00")     # 98 x 380.00 = 37240.00 ; 98 - 100
        assert (r.three_way_match_status, r.qty_delta) == ("QTY_MISMATCH", D("-2.000"))
        assert r.reasons == ("INVOICE_QTY_DIFFERS_FROM_CHALLAN",)

    def test_qty_mismatch_invoice_above_challan(self):
        r = self.mat(qty="105.000", amount="39900.00")    # 105 x 380.00
        assert (r.three_way_match_status, r.qty_delta) == ("QTY_MISMATCH", D("5.000"))

    def test_rate_mismatch(self):
        r = self.mat(rate="395.00", amount="39500.00")    # 100 x 395.00 ; 395.00 - 380.00 = 15.00
        assert (r.three_way_match_status, r.rate_delta, r.amount_delta) == ("RATE_MISMATCH", D("15.00"), D("0.00"))
        assert r.reasons == ("RATE_DIFFERS_FROM_PO",)

    def test_amount_that_is_not_qty_times_rate_is_a_rate_mismatch(self):
        r = self.mat(amount="38100.00")                   # 38100.00 - 100 x 380.00 = 100.00
        assert (r.three_way_match_status, r.amount_delta) == ("RATE_MISMATCH", D("100.00"))
        assert r.reasons == ("AMOUNT_NOT_QTY_TIMES_RATE",)

    def test_qty_is_reported_before_rate_when_both_wrong(self):
        r = self.mat(qty="98.000", rate="395.00", amount="38710.00")      # 98 x 395.00 = 38710.00
        assert r.three_way_match_status == "QTY_MISMATCH"
        assert r.reasons == ("INVOICE_QTY_DIFFERS_FROM_CHALLAN", "RATE_DIFFERS_FROM_PO")

    def test_missing_challan_receipt_is_a_qty_mismatch(self):
        r = self.mat(received="0.000")
        assert (r.three_way_match_status, r.qty_delta, r.reasons) == ("QTY_MISMATCH", D("100.000"), ("NO_RECEIPT_FOR_CHALLAN",))

    def test_invoicing_beyond_po_qty_is_a_qty_mismatch(self):
        r = self.mat(prior="60.000")                       # 60 + 100 > 150
        assert (r.three_way_match_status, r.reasons) == ("QTY_MISMATCH", ("EXCEEDS_PO_QTY",))

    def test_float_inputs_rejected(self):
        with pytest.raises(TypeError):
            match_material_invoice(100.0, D("380.00"), D("38000.00"), D("100"), D("380.00"), D("150"))

    def test_rental_hourly_units_and_match(self):
        logs = [(date(2026, 12, 1), D("100.0"), D("108.5")), (date(2026, 12, 2), D("108.5"), D("140.0"))]
        units = rental_billable_units("HOURLY", "HOURS", logs)
        assert units == D("40.000")                        # 8.5 + 31.5
        r = match_rental_invoice(D("40.000"), D("1500.00"), D("60000.00"), D("1500.00"), units)
        assert r.three_way_match_status == "MATCHED"       # 40 x 1500.00 = 60000.00

    def test_rental_overbilling_is_a_qty_mismatch(self):
        r = match_rental_invoice(D("45.000"), D("1500.00"), D("67500.00"), D("1500.00"), D("40.000"))
        assert (r.three_way_match_status, r.qty_delta) == ("QTY_MISMATCH", D("5.000"))      # 45 - 40

    def test_rental_underbilling_is_allowed_and_prior_invoices_reduce_availability(self):
        assert match_rental_invoice(D("30.000"), D("1500.00"), D("45000.00"), D("1500.00"),
                                    D("40.000")).three_way_match_status == "MATCHED"
        r = match_rental_invoice(D("40.000"), D("1500.00"), D("60000.00"), D("1500.00"), D("40.000"), D("10.000"))
        assert (r.three_way_match_status, r.qty_delta) == ("QTY_MISMATCH", D("10.000"))     # 40 - (40 - 10)

    def test_rental_rate_mismatch(self):
        r = match_rental_invoice(D("40.000"), D("1600.00"), D("64000.00"), D("1500.00"), D("40.000"))
        assert (r.three_way_match_status, r.rate_delta) == ("RATE_MISMATCH", D("100.00"))

    def test_daily_and_monthly_billing_units(self):
        logs = [(date(2026, 12, 1), D("0"), D("5")), (date(2026, 12, 1), D("5"), D("9")),
                (date(2026, 12, 2), D("9"), D("12")), (date(2027, 1, 3), D("12"), D("20"))]
        assert rental_billable_units("DAILY", "KM", logs) == D("3")        # 12-01, 12-02, 01-03
        assert rental_billable_units("MONTHLY", "KM", logs) == D("2")      # Dec-2026, Jan-2027
        with pytest.raises(EngineError):
            rental_billable_units("HOURLY", "KM", logs)

    @pytest.mark.parametrize("category,expected", [("MATERIAL", True), ("RENTAL", True),
                                                   ("SUBCONTRACTOR", False), ("SERVICE", False)])
    def test_only_material_and_rental_are_matched(self, category, expected):
        assert requires_match(category) is expected

    def test_unknown_category_rejected(self):
        with pytest.raises(EngineError):
            requires_match("MISC")

    def test_itc_due_date_is_180_days_after_invoice_date(self):
        # Dec-1 +30 = Dec-31, +31 = Jan-31, +28 = Feb-28, +31 = Mar-31, +30 = Apr-30, +30 = May-30 (180 d)
        assert gst_180_day_itc_due_date(date(2026, 12, 1)) == date(2027, 5, 30)

    def test_mismatch_blocks_approval_without_a_resolution(self):
        for status in ("QTY_MISMATCH", "RATE_MISMATCH"):
            with pytest.raises(MismatchUnresolvedError):
                check_invoice_approval(status, "BILLING_ENGINEER", D("200000.00"), D("44840.00"), None)
            with pytest.raises(MismatchUnresolvedError):
                check_invoice_approval(status, "ADMIN", D("500000.00"), D("44840.00"), "   ")
            check_invoice_approval(status, "BILLING_ENGINEER", D("200000.00"), D("44840.00"), "vendor credit note CN-7")

    def test_matched_and_non_matchable_invoices_approve_without_a_note(self):
        check_invoice_approval("MATCHED", "BILLING_ENGINEER", D("200000.00"), D("44840.00"), None)
        check_invoice_approval(None, "ADMIN", D("500000.00"), D("44840.00"), None)

    def test_approval_limit_and_role_are_enforced(self):
        with pytest.raises(ApprovalLimitExceededError):
            check_invoice_approval("MATCHED", "BILLING_ENGINEER", D("200000.00"), D("200000.01"), None)
        check_invoice_approval("MATCHED", "BILLING_ENGINEER", D("200000.00"), D("200000.00"), None)
        with pytest.raises(ApprovalNotAuthorizedError):
            check_invoice_approval("MATCHED", "SITE_ENGINEER", D("0"), D("0"), None)


# =========================================================================
# Subcontractor settlement
# =========================================================================
def emb(sub, code, qty, entry="ADD", approval="APPROVED", hold="READY", day=5):
    return SimpleNamespace(subcontractor_id=sub, boq_item_code=code, computed_qty=D(qty), entry_type=entry,
                           billing_engineer_emb_approval=approval, billing_hold_status=hold,
                           timestamp=at(day, 11))


class TestSettlement:
    AS_OF = date(2026, 12, 20)

    def settle(self, sub_qty, billable, previous, rates=None, pct="10", outstanding="400.00", muster=45, alloc=38):
        return compute_settlement("SC-01", {k: D(v) for k, v in sub_qty.items()},
                                  {k: D(v) for k, v in billable.items()},
                                  {k: D(v) for k, v in previous.items()},
                                  {k: D(v) for k, v in (rates or {"SHT-01": "85.50"}).items()},
                                  D(pct), D(outstanding), muster, alloc)

    def test_verified_qty_is_capped_by_client_billable_qty(self):
        # cap min(120, 100) = 100 ; increment 100 - 40 = 60.000 ; 60.000 x 85.50 = 5130.00
        # advance min(10% x 5130.00 = 513.00, outstanding 400.00) = 400.00 ; net 5130.00 - 400.00 = 4730.00
        r = self.settle({"SHT-01": "120"}, {"SHT-01": "100"}, {"SHT-01": "40"})
        assert [(ln.verified_work_qty, ln.line_amount) for ln in r.lines] == [(D("60.000"), D("5130.00"))]
        assert (r.verified_work_qty, r.gross_payable, r.advance_deducted, r.net_payable) == (
            D("60.000"), D("5130.00"), D("400.00"), D("4730.00"))

    def test_advance_recovery_pct_when_balance_is_ample(self):
        r = self.settle({"SHT-01": "100"}, {"SHT-01": "100"}, {}, outstanding="100000.00")
        # 100.000 x 85.50 = 8550.00 ; 10% = 855.00 ; net 7695.00
        assert (r.gross_payable, r.advance_deducted, r.net_payable) == (D("8550.00"), D("855.00"), D("7695.00"))

    def test_held_work_becomes_a_recovery_line_and_no_advance_is_taken(self):
        # previously settled 100, now only 80 verified -> -20.000 x 85.50 = -1710.00
        r = self.settle({"SHT-01": "80"}, {"SHT-01": "80"}, {"SHT-01": "100"})
        assert (r.gross_payable, r.advance_deducted, r.net_payable) == (D("-1710.00"), D("0.00"), D("-1710.00"))

    def test_nothing_new_to_pay_gives_no_lines(self):
        r = self.settle({"SHT-01": "100"}, {"SHT-01": "100"}, {"SHT-01": "100"})
        assert r.lines == () and r.gross_payable == D("0.00") and r.net_payable == D("0.00")

    def test_missing_piece_rate_is_rejected(self):
        with pytest.raises(EngineError):
            self.settle({"MAS-01": "10"}, {"MAS-01": "10"}, {})

    def test_muster_vs_allocated_headcount_variance(self):
        assert self.settle({}, {}, {}, muster=45, alloc=38).muster_vs_allocated_headcount_variance == 7
        assert headcount_variance(30, 34) == -4
        with pytest.raises(EngineError):
            headcount_variance(-1, 0)

    def test_hold_billing_pending_rejected_and_other_subs_never_count(self):
        rows = [
            emb("SC-01", "SHT-01", "50.000"),                                           # counts
            emb("SC-01", "SHT-01", "30.000", hold="HOLD_BILLING"),                      # failed cube pour
            emb("SC-01", "SHT-01", "20.000", approval="PENDING"),
            emb("SC-01", "SHT-01", "10.000", approval="REJECTED"),
            emb("SC-02", "SHT-01", "99.000"),                                           # another subcontractor
            emb("SC-01", "SHT-01", "5.000", entry="DEDUCT"),                            # -5
            emb("SC-01", "SHT-01", "7.000", day=25),                                    # after as_of
        ]
        assert subcontractor_net_qty_by_item(rows, "SC-01", self.AS_OF) == {"SHT-01": D("45.000")}   # 50 - 5

    def test_cutover_date_excludes_pre_cutover_rows(self):
        rows = [emb("SC-01", "SHT-01", "50.000", day=3), emb("SC-01", "SHT-01", "8.000", day=9)]
        assert subcontractor_net_qty_by_item(rows, "SC-01", self.AS_OF, after=date(2026, 12, 5)) == {
            "SHT-01": D("8.000")}


# =========================================================================
# EoT
# =========================================================================
def hin(hid, party, start, end, wbs="WBS-A", section="SEC-A"):
    return SimpleNamespace(hindrance_id=hid, section_id=section, wbs_code=wbs, responsibility_party=party,
                           start_time=start, end_time=end)


class TestEot:
    def test_downtime_hours(self):
        assert downtime_hours(at(1, 10), at(1, 15, 30)) == D("5.50")
        assert downtime_hours(at(1, 22), at(2, 1, 30)) == D("3.50")
        assert downtime_hours(at(1, 10), at(1, 10, 20)) == D("0.33")           # 1200 s / 3600 = 0.3333
        with pytest.raises(EngineError):
            downtime_hours(at(1, 10), at(1, 9))

    def test_client_and_weather_are_excused_contractor_and_vendor_are_not(self):
        rows = [hin(1, "CLIENT", at(1, 10), at(1, 14)), hin(2, "WEATHER", at(2, 9), at(2, 13), wbs="WBS-B"),
                hin(3, "CONTRACTOR", at(3, 9), at(3, 17)), hin(4, "VENDOR", at(4, 9), at(4, 17))]
        r = excused_delay(rows)
        assert r.excluded_hindrance_ids == (3, 4)
        assert [(e.hindrance_id, e.excused_hours) for e in r.entries] == [(1, D("4.00")), (2, D("4.00"))]
        assert (r.total_excused_hours, r.total_excused_delay_days) == (D("8.00"), D("1.00"))   # 8 h / 8 h-day
        assert r.affected_wbs == ("WBS-A", "WBS-B")

    def test_overlapping_hindrances_are_counted_once(self):
        # 10-14 CLIENT and 12-18 WEATHER overlap 12-14: union 10-18 = 8 h (4 + 4)
        r = excused_delay([hin(1, "CLIENT", at(1, 10), at(1, 14)), hin(2, "WEATHER", at(1, 12), at(1, 18))])
        assert [(e.hindrance_id, e.excused_hours) for e in r.entries] == [(1, D("4.00")), (2, D("4.00"))]
        assert r.total_excused_delay_days == D("1.00")

    def test_a_calendar_day_is_capped_at_working_hours(self):
        # Dec-2 08:00 -> Dec-3 02:00: Dec-2 has 16 h -> capped 8 ; Dec-3 has 2 h -> 10 h total
        r = excused_delay([hin(1, "CLIENT", at(2, 8), at(3, 2))])
        assert (r.total_excused_hours, r.total_excused_delay_days) == (D("10.00"), D("1.25"))   # 10 / 8

    def test_combined_example(self):
        rows = [hin(1, "CLIENT", at(1, 10), at(1, 14)), hin(2, "WEATHER", at(1, 12), at(1, 18)),
                hin(3, "CONTRACTOR", at(1, 9), at(1, 17)), hin(5, "CLIENT", at(2, 8), at(3, 2))]
        r = excused_delay(rows)
        assert (r.total_excused_hours, r.total_excused_delay_days) == (D("18.00"), D("2.25"))   # 8 + 10 ; 18 / 8
        assert r.excluded_hindrance_ids == (3,)

    def test_custom_working_day_length(self):
        r = excused_delay([hin(1, "CLIENT", at(1, 8), at(1, 20))], D("10"))     # 12 h capped at 10 ; 10 / 10
        assert (r.total_excused_hours, r.total_excused_delay_days) == (D("10.00"), D("1.00"))

    def test_no_excusable_delay(self):
        r = excused_delay([hin(1, "CONTRACTOR", at(1, 8), at(1, 12))])
        assert (r.total_excused_delay_days, r.affected_wbs, r.entries) == (D("0.00"), (), ())

    def test_bad_working_day_rejected(self):
        with pytest.raises(EngineError):
            excused_delay([], D("0"))
        with pytest.raises(TypeError):
            excused_delay([], 8)


# =========================================================================
# Accounting vouchers
# =========================================================================
def bill(**kw):
    base = dict(ra_bill_no="RA-001", as_of=date(2026, 12, 20), current_bill_gross_amount=D("1000000.00"),
                gst_payable=D("180000.00"), retention_deduction=D("50000.00"), advance_adjustment=D("100000.00"),
                it_tds_deduction=D("20000.00"), gst_tds_deduction=D("20000.00"), bocw_cess_deduction=D("10000.00"),
                net_receivable_amount=D("980000.00"))
    base.update(kw)
    return SimpleNamespace(**base)


class TestVouchers:
    def test_purchase_voucher_balances(self):
        v = purchase_voucher("MATERIAL", "INV-77", date(2026, 12, 12), "Sandbox Cement Traders",
                             D("38000.00"), D("6840.00"))               # 18% GST ; total 44840.00
        assert [(ln.ledger, ln.dr, ln.cr) for ln in v.lines] == [
            ("Purchases - Materials", D("38000.00"), D("0.00")), ("Input GST", D("6840.00"), D("0.00")),
            ("Sandbox Cement Traders", D("0.00"), D("44840.00"))]
        assert v.total == D("44840.00")

    @pytest.mark.parametrize("category,ledger", [("RENTAL", "Machinery Hire Charges"),
                                                 ("SUBCONTRACTOR", "Subcontractor Charges"),
                                                 ("SERVICE", "Service Charges")])
    def test_non_material_categories_post_to_their_own_ledger(self, category, ledger):
        v = purchase_voucher(category, "INV-1", date(2026, 12, 12), "V", D("1000.00"), D("0.00"))
        assert v.lines[0].ledger == ledger and len(v.lines) == 2        # zero GST line is dropped

    def test_sales_voucher_from_ra_bill_balances(self):
        # net 1,000,000 + 180,000 - 50,000 - 100,000 - 20,000 - 20,000 - 10,000 = 980,000
        v = sales_voucher(bill(), "Sandbox Client")
        assert v.total == D("1180000.00")                                # Dr = Cr = gross + GST
        assert sum((ln.cr for ln in v.lines), D("0.00")) == D("1180000.00")

    def test_recovery_bill_posts_negative_deduction_to_the_other_side(self):
        v = sales_voucher(bill(current_bill_gross_amount=D("100000.00"), gst_payable=D("18000.00"),
                               retention_deduction=D("-5000.00"), advance_adjustment=D("0.00"),
                               it_tds_deduction=D("0.00"), gst_tds_deduction=D("0.00"),
                               bocw_cess_deduction=D("0.00"), net_receivable_amount=D("123000.00")), "C")
        retention = [ln for ln in v.lines if ln.ledger == "Retention Receivable"][0]
        assert (retention.dr, retention.cr) == (D("0.00"), D("5000.00"))
        assert v.total == D("123000.00")

    def test_unbalanced_bill_is_refused(self):
        with pytest.raises(UnbalancedVoucherError):
            sales_voucher(bill(net_receivable_amount=D("980000.01")), "C")

    def test_settlement_and_petty_cash_vouchers(self):
        v = settlement_voucher("SET-1", date(2026, 12, 20), "Sandbox Shuttering Works",
                               D("5130.00"), D("513.00"), D("4617.00"))
        assert v.total == D("5130.00")                                   # 513.00 + 4617.00
        p = petty_cash_voucher("PC-9", date(2026, 12, 12), D("1250.50"), "tea and ropes")
        assert (p.lines[0].dr, p.lines[1].cr) == (D("1250.50"), D("1250.50"))

    def test_settlement_voucher_that_does_not_add_up_is_refused(self):
        with pytest.raises(UnbalancedVoucherError):
            settlement_voucher("SET-1", date(2026, 12, 20), "S", D("5130.00"), D("513.00"), D("4617.01"))

    def test_float_amounts_rejected(self):
        with pytest.raises(TypeError):
            petty_cash_voucher("PC", date(2026, 12, 12), 10.5, "x")


# =========================================================================
# Bar Bending Schedule
# =========================================================================
class TestBbs:
    def test_12mm_bar_weight_is_exact(self):
        # 12^2 / 162 = 0.8888.. kg/m ; x 4.500 m = 4.000 ; x 10 bars = 40.000 kg
        assert theoretical_steel_weight_kg(D("12"), D("4.500"), 10) == D("40.000")

    def test_16mm_bar_weight_rounds_half_up_to_3dp(self):
        # 16^2 / 162 x 7.250 x 24 = 256 / 162 x 174 = 274.96296.. -> 274.963
        assert theoretical_steel_weight_kg(D("16"), D("7.250"), 24) == D("274.963")

    def test_stated_weight_must_agree(self):
        assert validate_bbs_weight(D("12"), D("4.500"), 10, D("40.000")) == D("40.000")
        with pytest.raises(BbsWeightMismatchError):
            validate_bbs_weight(D("12"), D("4.500"), 10, D("40.001"))

    @pytest.mark.parametrize("args", [(D("0"), D("4.5"), 10), (D("12"), D("0"), 10), (D("12"), D("4.5"), 0),
                                      (D("12"), D("4.5"), True)])
    def test_invalid_inputs_rejected(self, args):
        with pytest.raises(EngineError):
            theoretical_steel_weight_kg(*args)

    def test_float_rejected(self):
        with pytest.raises(TypeError):
            theoretical_steel_weight_kg(12.0, D("4.5"), 10)
