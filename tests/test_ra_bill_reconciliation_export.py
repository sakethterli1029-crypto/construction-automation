"""RA bill eMB reconciliation + client export (PDF / Excel). Pure tests: no database, no network.

Covers the attribution rule (approved + READY, post-cutover, inside the bill window), HOLD_BILLING exclusion with
reasons, opening/previous/current/cumulative quantities, exact rupee parity, and the real xlsx / pdf bytes
(DRAFT watermark only on drafts).
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from uuid import UUID

import pytest
from openpyxl import load_workbook
from reportlab import rl_config

from app.engine.ra_reconciliation import (
    hold_reason, item_reconciliation, item_summary, partition_emb, window_lower_bound,
)
from app.services import ra_bill_export
from app.services.ra_bill_report import _with_names

D = Decimal
RATES = {"RCC": D("8100.00"), "PCC": D("5600.00")}
POUR = UUID("11111111-1111-1111-1111-111111111111")


def ts(day: int, month: int = 12):
    return datetime(2026, month, day, 6, 30, tzinfo=timezone.utc)      # 12:00 IST, same calendar day


def emb(n, day, item="RCC", qty="10.000", cum="10.000", etype="ADD", approval="APPROVED", hold="READY", pour=None):
    return SimpleNamespace(emb_entry_id=UUID(int=n), timestamp=ts(day), section_id="SEC-1", wbs_code="WBS-1",
                           boq_item_code=item, entry_type=etype, unit="CUM", computed_qty=D(qty),
                           cumulative_qty=D(cum), billing_engineer_emb_approval=approval, billing_hold_status=hold,
                           pour_batch_id=pour)


# ------------------------------------------------------------------------------------------------ attribution
class TestPartition:
    def test_only_approved_ready_rows_inside_the_window_are_included(self):
        rows = [
            emb(1, 10),                                             # before the window (earlier bill / cutover)
            emb(2, 11),                                             # in
            emb(3, 12, approval="PENDING"),                         # not approved
            emb(4, 12, approval="REJECTED"),                        # rejected
            emb(5, 13, hold="HOLD_BILLING", pour=POUR),             # held
            emb(6, 14, etype="DEDUCT", qty="2.000", cum="8.000"),   # in, subtracts
            emb(7, 16),                                             # after as_of
        ]
        inc, held = partition_emb(rows, RATES, as_of=date(2026, 12, 15), cutover_date=date(2026, 12, 1),
                                  window_after=date(2026, 12, 10))
        assert [l.emb_entry_id.int for l in inc] == [2, 6]
        assert [l.signed_qty for l in inc] == [D("10.000"), D("-2.000")]
        assert [l.emb_entry_id.int for l in held] == [5]

    def test_amounts_are_exact_decimal_products_and_deduct_is_negative(self):
        inc, _ = partition_emb([emb(1, 12, qty="3.333"), emb(2, 12, etype="DEDUCT", qty="0.111")], RATES,
                               date(2026, 12, 15), None, None)
        assert [l.amount for l in inc] == [D("3.333") * D("8100.00"), D("-0.111") * D("8100.00")]
        assert all(isinstance(l.amount, Decimal) and isinstance(l.signed_qty, Decimal) for l in inc)

    def test_opening_quantities_are_never_rebilled_rows_on_or_before_cutover_are_excluded(self):
        rows = [emb(1, 1), emb(2, 2), emb(3, 3)]
        inc, held = partition_emb(rows, RATES, date(2026, 12, 15), date(2026, 12, 2), date(2026, 12, 2))
        assert [l.emb_entry_id.int for l in inc] == [3] and held == []

    def test_held_rows_on_or_before_the_cutover_are_not_reported(self):
        rows = [emb(1, 1, hold="HOLD_BILLING"), emb(2, 5, hold="HOLD_BILLING")]
        _, held = partition_emb(rows, RATES, date(2026, 12, 15), date(2026, 12, 2), date(2026, 12, 2))
        assert [l.emb_entry_id.int for l in held] == [2]

    def test_previous_quantity_excludes_the_row_itself(self):
        inc, _ = partition_emb([emb(1, 12, qty="4.000", cum="14.000")], RATES, date(2026, 12, 15), None, None)
        assert inc[0].previous_qty == D("10.000") and inc[0].cumulative_qty == D("14.000")

    def test_window_lower_bound(self):
        assert window_lower_bound(None, []) is None
        assert window_lower_bound(date(2026, 12, 1), [date(2026, 12, 9), date(2026, 12, 5)]) == date(2026, 12, 9)
        assert window_lower_bound(None, [date(2026, 12, 5)]) == date(2026, 12, 5)


# ------------------------------------------------------------------------------------- reconciliation arithmetic
def lines(*specs):
    return [SimpleNamespace(boq_item_code=c, qty=D(q), unit_rate=RATES[c], amount=D(a), gst_slab=D("18"),
                            retention_pct=D("5")) for c, q, a in specs]


class TestItemReconciliation:
    def test_matching_item_reports_zero_variance(self):
        inc, _ = partition_emb([emb(1, 12, qty="10.000"), emb(2, 13, qty="5.000", cum="15.000")], RATES,
                               date(2026, 12, 15), None, None)
        out = item_reconciliation(inc, lines(("RCC", "15.000", "121500.00")))
        assert out == [{"boq_item_code": "RCC", "included_qty": D("15.000"), "bill_qty": D("15.000"),
                        "variance_qty": D("0.000"), "included_amount": D("121500.00"), "bill_amount": D("121500.00"),
                        "variance_amount": D("0.00"), "matches": True}]

    def test_a_late_approved_row_shows_as_variance_not_hidden(self):
        inc, _ = partition_emb([emb(1, 12, qty="10.000")], RATES, date(2026, 12, 15), None, None)
        out = item_reconciliation(inc, lines(("RCC", "15.000", "121500.00")))[0]
        assert out["matches"] is False and out["variance_qty"] == D("5.000") and out["variance_amount"] == D("40500.00")

    def test_item_only_in_rows_or_only_on_the_bill_is_listed(self):
        inc, _ = partition_emb([emb(1, 12, item="PCC", qty="2.000")], RATES, date(2026, 12, 15), None, None)
        out = {r["boq_item_code"]: r for r in item_reconciliation(inc, lines(("RCC", "1.000", "8100.00")))}
        assert out["PCC"]["bill_qty"] == D("0.000") and out["RCC"]["included_qty"] == D("0.000")

    def test_summary_is_opening_plus_previous_plus_current(self):
        boq = {"RCC": SimpleNamespace(item_description="RCC M25", unit="CUM")}
        out = item_summary(lines(("RCC", "15.000", "121500.00")), boq, {"RCC": D("100.000")}, {"RCC": D("20.000")})[0]
        assert (out["opening_qty"], out["previous_bills_qty"], out["current_qty"], out["cumulative_qty"]) == (
            D("100.000"), D("20.000"), D("15.000"), D("135.000"))


class TestHoldReason:
    FAIL = {"pass_fail_status": "FAIL", "ncr_id": "NCR-9", "ncr_closure_signoff": False,
            "compressive_strength_mpa": D("18.00"), "target_characteristic_strength_mpa": D("25.00"),
            "cube_test_age_days": 28}

    def test_failed_cube_names_strength_target_age_and_open_ncr(self):
        msg = hold_reason(POUR, {POUR: [self.FAIL]})
        assert "18.00 MPa < target 25.00 MPa at 28 days" in msg and "NCR-9" in msg and "Director" in msg

    def test_closed_ncr_awaiting_release(self):
        assert "closed, awaiting release" in hold_reason(POUR, {POUR: [{**self.FAIL, "ncr_closure_signoff": True}]})

    def test_nothing_is_invented_when_no_failed_check_exists(self):
        assert "no failed QA/QC check" in hold_reason(POUR, {POUR: [{**self.FAIL, "pass_fail_status": "PASS"}]})
        assert "no pour batch" in hold_reason(None, {})


# ------------------------------------------------------------------------------------------------- the documents
def make_report(status="DIRECTOR_APPROVED"):
    rows = [emb(1, 12, qty="10.000", cum="110.000"), emb(2, 13, qty="2.000", cum="108.000", etype="DEDUCT")]
    inc, _ = partition_emb(rows, RATES, date(2026, 12, 15), None, None)
    bill_lines = lines(("RCC", "8.000", "64800.00"))
    boq = {"RCC": SimpleNamespace(item_description="RCC M25 in slabs <&> test", unit="CUM")}
    sections = {"SEC-1": "BLOCK-A-GF"}
    bill = {"project_id": "PRJ-T", "ra_bill_no": "RA-07", "client_category": "PRIVATE_COMMERCIAL",
            "as_of": date(2026, 12, 15), "current_bill_gross_amount": D("64800.00"),
            "cumulative_billed_amount": D("1264800.00"), "retention_deduction": D("3240.00"),
            "advance_adjustment": D("6480.00"), "it_tds_deduction": D("648.00"), "gst_tds_deduction": D("0.00"),
            "bocw_cess_deduction": D("648.00"), "gst_payable": D("11664.00"), "net_receivable_amount": D("65100.00"),
            "ra_bill_approval_status": status, "ra_bill_submission_date": None}
    return {"project": {"project_id": "PRJ-T", "project_name": "Test Tower", "client_name": "ACME Realty",
                        "client_category": "PRIVATE_COMMERCIAL"},
            "bill": bill, "is_draft": status == "DRAFT", "opening_billed_amount": D("500000.00"),
            "previous_cumulative_billed": D("1200000.00"), "included": _with_names(inc, sections),
            "included_total_amount": D("64800.00"), "by_item": item_reconciliation(inc, bill_lines),
            "item_summary": item_summary(bill_lines, boq, {"RCC": D("100.000")}, {"RCC": D("2.000")})}


class TestFormatting:
    @pytest.mark.parametrize("value,text", [(D("0"), "0.00"), (D("999.5"), "999.50"), (D("1000"), "1,000.00"),
                                            (D("1470058.40"), "14,70,058.40"), (D("-12345678.5"), "-1,23,45,678.50")])
    def test_indian_grouping(self, value, text):
        assert ra_bill_export.fmt_inr(value) == text

    def test_filenames_mark_drafts(self):
        assert ra_bill_export.filename(make_report(), "pdf") == "RA_Bill_PRJ-T_RA-07.pdf"
        assert ra_bill_export.filename(make_report("DRAFT"), "xlsx") == "RA_Bill_PRJ-T_RA-07_DRAFT.xlsx"


def sheet_text(ws):
    return [tuple(c for c in row) for row in ws.iter_rows(values_only=True) if any(v is not None for v in row)]


class TestExcel:
    def wb(self, status="DIRECTOR_APPROVED"):
        return load_workbook(BytesIO(ra_bill_export.build_xlsx(make_report(status))))

    def test_three_sheets_and_abstract_matches_the_stored_bill_exactly(self):
        wb = self.wb()
        assert wb.sheetnames == ["Abstract", "eMB Summary", "Measurement Book"]
        facts = dict(r[:2] for r in sheet_text(wb["Abstract"]))
        assert facts["Client"] == "ACME Realty" and facts["Client category"] == "PRIVATE_COMMERCIAL"
        assert facts["RA bill no."] == "RA-07" and facts["Bill / as-of date"] == "2026-12-15"
        expected = {"Opening billed amount (before cutover, inside the previous cumulative)": "500000.00",
                    "Previous cumulative billed amount": "1200000.00", "Current bill gross amount": "64800.00",
                    "Cumulative billed amount (after this bill)": "1264800.00", "Add: GST payable": "11664.00",
                    "Less: Retention deduction": "3240.00", "Less: Advance adjustment": "6480.00",
                    "Less: Income Tax TDS": "648.00", "Less: GST TDS": "0.00", "Less: BOCW labour cess": "648.00",
                    "Net receivable amount": "65100.00"}
        for label, amount in expected.items():
            assert D(str(facts[label])).quantize(D("0.01")) == D(amount), label

    def test_measurement_book_lists_every_included_line_with_signed_current_qty_and_a_total(self):
        rows = sheet_text(self.wb()["Measurement Book"])
        body = [r for r in rows if r[1] and len(str(r[1])) == 36]
        assert [D(str(r[7])) for r in body] == [D("10.000"), D("-2.000")]
        assert [D(str(r[6])) for r in body] == [D("100.000"), D("110.000")]       # opening / previous qty
        assert [D(str(r[10])) for r in body] == [D("81000.00"), D("-16200.00")]
        assert D(str(rows[-1][10])) == D("64800.00") == sum(D(str(r[10])) for r in body)

    def test_summary_sheet_has_opening_previous_current_cumulative_rate_amount(self):
        rows = sheet_text(self.wb()["eMB Summary"])
        r = next(x for x in rows if x[0] == "RCC")
        assert [D(str(v)) for v in r[3:9]] == [D("100.000"), D("2.000"), D("8.000"), D("110.000"), D("8100.00"),
                                              D("64800.00")]

    def test_draft_is_marked_and_approved_is_not(self):
        assert any(DRAFT in str(r[0]) for r in sheet_text(self.wb("DRAFT")["Abstract"])
                   for DRAFT in [ra_bill_export.DRAFT_NOTE])
        assert not any(ra_bill_export.DRAFT_NOTE in str(r[0]) for r in sheet_text(self.wb()["Abstract"]))


class TestPdf:
    @pytest.fixture(autouse=True)
    def readable_streams(self, monkeypatch):
        monkeypatch.setattr(rl_config, "pageCompression", 0)
        monkeypatch.setattr(rl_config, "useA85", 0)

    def test_valid_pdf_with_the_abstract_and_special_characters_escaped(self):
        pdf = ra_bill_export.build_pdf(make_report())
        assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
        assert b"14,70,058.40" not in pdf and b"65,100.00" in pdf and b"ACME Realty" in pdf

    def test_draft_watermark_only_on_drafts(self):
        assert b"DRAFT" in ra_bill_export.build_pdf(make_report("DRAFT"))
        assert b"DRAFT" not in ra_bill_export.build_pdf(make_report("CERTIFIED"))
