"""Accounting voucher construction for the accounting_voucher_export_payload.

We do not keep a ledger (CLAUDE.md: no double-entry accounting); we only emit clean, balanced
vouchers for Excel / Tally Prime to import. Every voucher is asserted balanced
(sum of debits == sum of credits, exact Decimal) at construction. A negative amount on a
natural side (e.g. a recovery RA bill) is posted to the opposite side instead.

GST is posted as a single unsplit "Input GST" / "Output GST" ledger; the accountant splits it
into CGST / SGST / IGST in Tally (place of supply is not captured by this system).
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, List, Optional, Tuple

from app.engine.decimal_utils import ZERO, q2, require_decimal
from app.engine.errors import EngineError, UnbalancedVoucherError

EXPENSE_LEDGER_BY_CATEGORY = {
    "MATERIAL": "Purchases - Materials",
    "RENTAL": "Machinery Hire Charges",
    "SUBCONTRACTOR": "Subcontractor Charges",
    "SERVICE": "Service Charges",
}


@dataclass(frozen=True)
class VoucherLine:
    ledger: str
    dr: Decimal
    cr: Decimal


@dataclass(frozen=True)
class Voucher:
    voucher_type: str          # Purchase | Sales | Journal | Payment
    voucher_no: str
    voucher_date: date
    party: Optional[str]
    narration: str
    lines: Tuple[VoucherLine, ...]

    @property
    def total(self) -> Decimal:
        return sum((ln.dr for ln in self.lines), q2(ZERO))


def _dr(ledger: str, amount: Decimal) -> Optional[VoucherLine]:
    amount = q2(require_decimal("amount", amount))
    if amount == 0:
        return None
    return VoucherLine(ledger, amount, q2(ZERO)) if amount > 0 else VoucherLine(ledger, q2(ZERO), -amount)


def _cr(ledger: str, amount: Decimal) -> Optional[VoucherLine]:
    return _dr(ledger, -require_decimal("amount", amount))


def _voucher(voucher_type, voucher_no, voucher_date, party, narration, lines: Iterable[Optional[VoucherLine]]) -> Voucher:
    kept = tuple(ln for ln in lines if ln is not None)
    debit = sum((ln.dr for ln in kept), q2(ZERO))
    credit = sum((ln.cr for ln in kept), q2(ZERO))
    if debit != credit or not kept:
        raise UnbalancedVoucherError(f"{voucher_type} {voucher_no}: debit {debit} != credit {credit}")
    return Voucher(voucher_type, voucher_no, voucher_date, party, narration, kept)


def purchase_voucher(invoice_category: str, vendor_invoice_no: str, invoice_date: date, vendor_name: str,
                     invoice_amount: Decimal, gst_amount: Decimal, narration: str = "") -> Voucher:
    """Dr expense (taxable value) + Dr Input GST; Cr vendor (invoice total)."""
    if invoice_category not in EXPENSE_LEDGER_BY_CATEGORY:
        raise EngineError(f"unknown invoice_category {invoice_category!r}")
    total = q2(invoice_amount) + q2(gst_amount)
    return _voucher("Purchase", vendor_invoice_no, invoice_date, vendor_name,
                    narration or f"{invoice_category} invoice {vendor_invoice_no}",
                    [_dr(EXPENSE_LEDGER_BY_CATEGORY[invoice_category], invoice_amount),
                     _dr("Input GST", gst_amount), _cr(vendor_name, total)])


def sales_voucher(bill, client_name: str) -> Voucher:
    """A Director-approved RA bill (RaBillAbstract or ra_bills row).
    Dr client (net receivable), retention, advance, TDS, GST TDS, BOCW cess; Cr work revenue + Output GST."""
    return _voucher("Sales", bill.ra_bill_no, bill.as_of, client_name, f"RA bill {bill.ra_bill_no}", [
        _dr(client_name, bill.net_receivable_amount),
        _dr("Retention Receivable", bill.retention_deduction),
        _dr("Advance from Client", bill.advance_adjustment),
        _dr("TDS Receivable - Income Tax", bill.it_tds_deduction),
        _dr("TDS Receivable - GST", bill.gst_tds_deduction),
        _dr("BOCW Labour Cess", bill.bocw_cess_deduction),
        _cr("Contract Work Revenue", bill.current_bill_gross_amount),
        _cr("Output GST", bill.gst_payable),
    ])


def settlement_voucher(settlement_id: str, as_of: date, subcontractor_name: str, gross_payable: Decimal,
                       advance_deducted: Decimal, net_payable: Decimal) -> Voucher:
    """Dr Subcontractor Charges (gross); Cr Subcontractor Advance (recovered) + Cr subcontractor (net)."""
    return _voucher("Journal", settlement_id, as_of, subcontractor_name, f"Subcontractor settlement {settlement_id}", [
        _dr("Subcontractor Charges", gross_payable),
        _cr("Subcontractor Advance", advance_deducted),
        _cr(subcontractor_name, net_payable),
    ])


def petty_cash_voucher(reference: str, expense_date: date, amount: Decimal, description: str) -> Voucher:
    return _voucher("Payment", reference, expense_date, None, description,
                    [_dr("Site Petty Cash Expenses", amount), _cr("Petty Cash", amount)])
