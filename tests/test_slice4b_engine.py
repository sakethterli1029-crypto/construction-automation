"""Slice 4B deterministic engine tests: approval authority matrix and executive MIS roll-ups.

Expected values are worked out by hand in the comments; every assertion is exact Decimal parity.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from app.engine.approvals import (
    authorize_decision, eligible, emb_batch_value, inbox_entry, is_director_only, po_total_amount,
    requires_director, variation_value,
)
from app.engine.errors import ApprovalLimitExceededError, ApprovalNotAuthorizedError, EngineError
from app.engine.mis import (
    actual_cost_rollup, bucket_for, itc_due_alerts, overdue_receivables_aging, project_gross_margin_pct,
)

D = Decimal


# =========================================================================
# Approval authority matrix
# =========================================================================
class TestApprovalAuthority:
    def test_po_total_rounds_each_line_half_up(self):
        lines = [NS(po_qty=D("100.000"), po_unit_rate=D("420.00")),     # 42000.00
                 NS(po_qty=D("3.333"), po_unit_rate=D("10.01"))]        # 33.36333 -> 33.36
        assert po_total_amount(lines) == D("42033.36")

    def test_po_total_half_up_boundary(self):
        assert po_total_amount([NS(po_qty=D("0.005"), po_unit_rate=D("1.00"))]) == D("0.01")

    def test_po_total_rejects_float(self):
        with pytest.raises(TypeError):
            po_total_amount([NS(po_qty=1.5, po_unit_rate=D("1.00"))])

    def test_variation_value_rounds_half_up(self):
        assert variation_value(D("12.500"), D("640.00")) == D("8000.00")
        assert variation_value(D("0.333"), D("10.01")) == D("3.33")       # 3.33333 -> 3.33
        with pytest.raises(ValueError):
            variation_value(D("1.000"), D("-1.00"))

    def test_emb_batch_value_signs_add_and_deduct(self):
        rows = [NS(entry_type="ADD", boq_item_code="RCC-1", length_m=D("10.000"), breadth_m=D("2.000"),
                   depth_or_height_m=D("0.150"), count_or_raw_qty=None),          # 3.000 x 5000.00 = 15000.00
                NS(entry_type="DEDUCT", boq_item_code="RCC-1", length_m=None, breadth_m=None,
                   depth_or_height_m=None, count_or_raw_qty=D("1.500"))]          # 1.500 x 5000.00 = 7500.00
        assert emb_batch_value(rows, {"RCC-1": D("5000.00")}) == D("7500.00")

    def test_emb_batch_value_of_pure_deductions_is_absolute(self):
        rows = [NS(entry_type="DEDUCT", boq_item_code="X", length_m=None, breadth_m=None,
                   depth_or_height_m=None, count_or_raw_qty=D("2.000"))]
        assert emb_batch_value(rows, {"X": D("100.00")}) == D("200.00")

    def test_emb_batch_value_needs_a_rate(self):
        rows = [NS(entry_type="ADD", boq_item_code="MISSING", length_m=None, breadth_m=None,
                   depth_or_height_m=None, count_or_raw_qty=D("1.000"))]
        with pytest.raises(EngineError, match="no BOQ rate"):
            emb_batch_value(rows, {})

    @pytest.mark.parametrize("gate, director_only", [
        ("EMB_BATCH", False), ("PURCHASE_ORDER", False), ("VENDOR_INVOICE", False),
        ("VARIATION_ORDER", True), ("NCR_CLOSURE", True), ("RA_BILL", True)])
    def test_director_only_gates(self, gate, director_only):
        assert is_director_only(gate) is director_only

    def test_admin_may_approve_a_po_exactly_at_their_limit(self):
        authorize_decision("PURCHASE_ORDER", "ADMIN", D("500000.00"), D("500000.00"))

    def test_admin_blocked_one_paisa_over_the_limit(self):
        with pytest.raises(ApprovalLimitExceededError, match="Director approval needed"):
            authorize_decision("PURCHASE_ORDER", "ADMIN", D("500000.00"), D("500000.01"))

    @pytest.mark.parametrize("gate", ["VARIATION_ORDER", "NCR_CLOSURE", "RA_BILL"])
    @pytest.mark.parametrize("role", ["ADMIN", "BILLING_ENGINEER", "SITE_ENGINEER"])
    def test_only_director_decides_director_gates(self, gate, role):
        with pytest.raises(ApprovalNotAuthorizedError):
            authorize_decision(gate, role, D("999999999.00"), None)

    @pytest.mark.parametrize("gate", ["VARIATION_ORDER", "NCR_CLOSURE", "RA_BILL"])
    def test_director_decides_director_gates_without_an_amount(self, gate):
        authorize_decision(gate, "DIRECTOR", D("0"), None)

    @pytest.mark.parametrize("role", ["SITE_ENGINEER", "STOREKEEPER", "SUPERVISOR", "OPERATOR"])
    def test_field_roles_never_decide_any_gate(self, role):
        for gate in ("EMB_BATCH", "PURCHASE_ORDER", "VENDOR_INVOICE"):
            assert eligible(gate, role, D("0"), D("1.00")) is False

    def test_limited_gate_needs_an_amount(self):
        with pytest.raises(EngineError, match="needs an amount"):
            authorize_decision("PURCHASE_ORDER", "ADMIN", D("500000.00"), None)

    def test_unknown_gate_is_refused(self):
        with pytest.raises(EngineError, match="unknown approval gate"):
            authorize_decision("PAYROLL", "DIRECTOR", D("1.00"), D("1.00"))

    def test_negative_amount_is_refused(self):
        with pytest.raises(ValueError):
            authorize_decision("PURCHASE_ORDER", "ADMIN", D("500000.00"), D("-1.00"))

    def test_requires_director(self):
        limits = [D("500000.00"), D("200000.00")]
        assert requires_director("PURCHASE_ORDER", D("500000.00"), limits) is False
        assert requires_director("PURCHASE_ORDER", D("500000.01"), limits) is True
        assert requires_director("RA_BILL", D("1.00"), limits) is True
        assert requires_director("PURCHASE_ORDER", D("1.00"), []) is True    # nobody non-Director can cover it

    def test_inbox_entry_over_cap_is_visible_but_not_decidable(self):
        e = inbox_entry("PURCHASE_ORDER", "BILLING_ENGINEER", D("200000.00"), D("300000.00"))
        assert (e.visible, e.can_decide) == (True, False)
        assert "Director approval needed" in e.reason

    def test_inbox_entry_hidden_for_roles_outside_the_gate(self):
        assert inbox_entry("VARIATION_ORDER", "BILLING_ENGINEER", D("200000.00"), None).visible is False
        assert inbox_entry("PURCHASE_ORDER", "SITE_ENGINEER", D("0"), D("1.00")).visible is False

    def test_inbox_entry_within_cap_is_decidable(self):
        e = inbox_entry("PURCHASE_ORDER", "ADMIN", D("500000.00"), D("42033.36"))
        assert (e.visible, e.can_decide, e.reason) == (True, True, None)


# =========================================================================
# Actual cost roll-up
# =========================================================================
def _cost_inputs():
    inv = lambda cat, status, day, amt: NS(invoice_category=cat, invoice_approval_status=status,  # noqa: E731
                                           invoice_date=day, invoice_amount=D(amt))
    invoices = [
        inv("MATERIAL", "APPROVED", date(2026, 11, 10), "100000.00"),     # counts
        inv("RENTAL", "APPROVED", date(2026, 11, 12), "50000.50"),        # counts
        inv("SUBCONTRACTOR", "APPROVED", date(2026, 11, 15), "80000.00"),  # settlements cover it
        inv("SERVICE", "PENDING", date(2026, 11, 16), "9999.00"),         # not approved
        inv("MATERIAL", "APPROVED", date(2026, 10, 31), "77777.00"),      # before cutover
        inv("MATERIAL", "APPROVED", date(2026, 12, 2), "55555.00"),       # after as_of
    ]
    settlements = [NS(period_end=date(2026, 11, 20), gross_payable=D("40000.00")),
                   NS(period_end=date(2026, 11, 25), gross_payable=D("-500.00")),    # recovery line
                   NS(period_end=date(2026, 10, 30), gross_payable=D("9000.00"))]    # before cutover
    att = lambda day, etype, muster, hours: NS(attendance_date=day, employment_type=etype, trade="MASON",  # noqa: E731
                                               morning_muster_headcount=muster, shift_hours=D(hours))
    attendance = [att(date(2026, 11, 5), "IN_HOUSE_DAILY_WAGE", 10, "8.0"),      # 10 x 800.00 = 8000.00
                  att(date(2026, 11, 6), "IN_HOUSE_DAILY_WAGE", 3, "4.0"),       # 3 x 800.00 x 4/8 = 1200.00
                  att(date(2026, 11, 6), "SUBCONTRACTOR", 20, "8.0")]            # paid via settlements
    petty = [NS(transaction_date=date(2026, 11, 7), site_petty_cash_expense=D("1234.56")),
             NS(transaction_date=date(2026, 10, 1), site_petty_cash_expense=D("999.00"))]
    logs = [NS(asset_id="A-OWN", log_date=date(2026, 11, 3)), NS(asset_id="A-OWN", log_date=date(2026, 11, 3)),
            NS(asset_id="A-OWN", log_date=date(2026, 11, 4)), NS(asset_id="A-RENT", log_date=date(2026, 11, 4))]
    return dict(opening_actual_cost_spent=D("1000000.00"), cutover_date=date(2026, 11, 1), as_of=date(2026, 12, 1),
                invoices=invoices, settlements=settlements, attendance=attendance,
                wage_rate_by_trade={"MASON": D("800.00")}, petty_cash=petty, machinery_logs=logs,
                owned_daily_cost_by_asset={"A-OWN": D("3500.00")})


class TestActualCostRollup:
    def test_full_roll_up_parity(self):
        r = actual_cost_rollup(**_cost_inputs())
        assert r.vendor_invoices == D("150000.50")             # 100000.00 + 50000.50
        assert r.subcontractor_settlements == D("39500.00")    # 40000.00 - 500.00
        assert r.in_house_labour == D("9200.00")               # 8000.00 + 1200.00
        assert r.petty_cash == D("1234.56")
        assert r.owned_plant == D("7000.00")                   # 2 distinct days x 3500.00
        assert r.post_cutover_actual_cost == D("206935.06")
        assert r.actual_cost == D("1206935.06")

    def test_no_cutover_counts_everything_up_to_as_of(self):
        kw = _cost_inputs()
        kw["cutover_date"] = None
        r = actual_cost_rollup(**kw)
        assert r.vendor_invoices == D("227777.50")             # + 77777.00 (pre-cutover is now in scope)
        assert r.subcontractor_settlements == D("48500.00")

    def test_as_of_excludes_later_activity(self):
        kw = _cost_inputs()
        kw["as_of"] = date(2026, 11, 11)
        r = actual_cost_rollup(**kw)
        assert r.vendor_invoices == D("100000.00")
        assert r.subcontractor_settlements == D("0.00")

    def test_missing_wage_rate_is_refused(self):
        kw = _cost_inputs()
        kw["wage_rate_by_trade"] = {}
        with pytest.raises(EngineError, match="standard_daily_wage_rate"):
            actual_cost_rollup(**kw)

    def test_float_amounts_are_refused(self):
        kw = _cost_inputs()
        kw["petty_cash"] = [NS(transaction_date=date(2026, 11, 7), site_petty_cash_expense=12.5)]
        with pytest.raises(TypeError):
            actual_cost_rollup(**kw)


# =========================================================================
# Receivables aging, margin, ITC
# =========================================================================
class TestReceivablesAging:
    @pytest.mark.parametrize("days, bucket", [(-5, "NOT_DUE"), (0, "NOT_DUE"), (1, "1-30"), (30, "1-30"),
                                              (31, "31-60"), (60, "31-60"), (61, "61-90"), (90, "61-90"),
                                              (91, "90+")])
    def test_bucket_edges(self, days, bucket):
        assert bucket_for(days) == bucket

    def test_aging_parity(self):
        bill = lambda no, status, sub, cert, net: NS(ra_bill_no=no, ra_bill_approval_status=status,  # noqa: E731
                                                     ra_bill_submission_date=sub, client_certification_date=cert,
                                                     net_receivable_amount=D(net))
        bills = [bill("RA-00", "CERTIFIED", date(2026, 8, 1), date(2026, 8, 10), "100000.00"),    # fully paid
                 bill("RA-01", "CERTIFIED", date(2026, 8, 25), date(2026, 9, 1), "500000.00"),
                 bill("RA-02", "SUBMITTED", date(2026, 11, 20), None, "250000.00"),
                 bill("RA-03", "DIRECTOR_APPROVED", None, None, "999999.00"),                     # not with client
                 bill("RA-04", "SUBMITTED", date(2026, 7, 1), None, "10000.00")]
        received = {"RA-00": D("100000.00"), "RA-01": D("200000.00")}
        r = overdue_receivables_aging(bills, received, 30, date(2026, 12, 12))
        assert [ln.ra_bill_no for ln in r.lines] == ["RA-01", "RA-02", "RA-04"]
        ra01, ra02, ra04 = r.lines
        assert (ra01.outstanding, ra01.due_date, ra01.overdue_days, ra01.bucket) == \
            (D("300000.00"), date(2026, 10, 1), 72, "61-90")
        assert (ra02.outstanding, ra02.due_date, ra02.overdue_days, ra02.bucket) == \
            (D("250000.00"), date(2026, 12, 20), -8, "NOT_DUE")
        assert (ra04.outstanding, ra04.due_date, ra04.overdue_days, ra04.bucket) == \
            (D("10000.00"), date(2026, 7, 31), 134, "90+")
        assert r.buckets == {"NOT_DUE": D("250000.00"), "1-30": D("0.00"), "31-60": D("0.00"),
                             "61-90": D("300000.00"), "90+": D("10000.00")}
        assert r.total_outstanding == D("560000.00")
        assert r.overdue_receivables_aging == D("310000.00")

    def test_submitted_bill_without_dates_is_refused(self):
        bad = NS(ra_bill_no="RA-09", ra_bill_approval_status="SUBMITTED", ra_bill_submission_date=None,
                 client_certification_date=None, net_receivable_amount=D("1.00"))
        with pytest.raises(EngineError, match="no submission or certification date"):
            overdue_receivables_aging([bad], {}, 0, date(2026, 12, 12))


class TestGrossMargin:
    def test_margin_parity(self):
        assert project_gross_margin_pct(D("1000000.00"), D("850000.00")) == D("15.00")

    def test_loss_making_project_is_negative(self):
        assert project_gross_margin_pct(D("100.00"), D("120.00")) == D("-20.00")

    def test_none_before_any_work(self):
        assert project_gross_margin_pct(D("0.00"), D("0.00")) is None

    def test_rounds_half_up(self):
        assert project_gross_margin_pct(D("3.00"), D("2.00")) == D("33.33")       # 33.3333...
        assert project_gross_margin_pct(D("8.00"), D("7.00")) == D("12.50")


class TestItcAlerts:
    def test_alert_parity_and_order(self):
        inv = lambda no, status, amt, gst, due: NS(vendor_invoice_no=no, invoice_approval_status=status,  # noqa: E731
                                                   invoice_amount=D(amt), gst_amount=D(gst),
                                                   gst_180_day_itc_due_date=due)
        invoices = [inv("INV-A", "APPROVED", "100000.00", "18000.00", date(2026, 12, 20)),
                    inv("INV-B", "PENDING", "10000.00", "1800.00", date(2026, 12, 1)),
                    inv("INV-C", "APPROVED", "100000.00", "18000.00", date(2027, 3, 1)),     # 79 days out
                    inv("INV-D", "APPROVED", "100000.00", "18000.00", date(2026, 12, 15)),   # fully paid
                    inv("INV-E", "REJECTED", "100000.00", "18000.00", date(2026, 12, 15)),
                    inv("INV-F", "APPROVED", "100000.00", "0.00", date(2026, 12, 15))]       # no GST
        paid = {"INV-A": D("50000.00"), "INV-D": D("118000.00")}
        alerts = itc_due_alerts(invoices, paid, date(2026, 12, 12))
        assert [(a.vendor_invoice_no, a.days_left, a.unpaid_amount, a.status) for a in alerts] == [
            ("INV-B", -11, D("11800.00"), "OVERDUE"),
            ("INV-A", 8, D("68000.00"), "DUE_SOON"),
        ]
        assert alerts[0].gst_amount == D("1800.00")

    def test_window_boundary_is_inclusive(self):
        inv = NS(vendor_invoice_no="X", invoice_approval_status="APPROVED", invoice_amount=D("100.00"),
                 gst_amount=D("18.00"), gst_180_day_itc_due_date=date(2027, 1, 11))
        assert len(itc_due_alerts([inv], {}, date(2026, 12, 12), window_days=30)) == 1    # exactly 30 days left
        assert len(itc_due_alerts([inv], {}, date(2026, 12, 11), window_days=30)) == 0    # 31 days left
