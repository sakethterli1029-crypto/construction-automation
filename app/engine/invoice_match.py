"""Vendor invoice reconciliation: 3-way match, ITC due date and the approval gate.

invoice_amount is the taxable value (excluding GST); gst_amount is separate and is not
matched. Only MATERIAL (PO vs gate challan vs invoice) and RENTAL (rate card vs machinery
logs vs invoice) invoices carry a three_way_match_status. SUBCONTRACTOR and SERVICE
invoices have no challan, so they are never matched and never raise a missing-challan
failure: they go straight to approval.

When both quantity and rate are wrong the status is QTY_MISMATCH (quantity first); the
detail lists every reason.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, Optional, Tuple

from app.engine.decimal_utils import ZERO, q2, q3, require_non_negative
from app.engine.errors import (
    ApprovalLimitExceededError, ApprovalNotAuthorizedError, EngineError, MismatchUnresolvedError,
)

MATCHABLE_CATEGORIES = frozenset({"MATERIAL", "RENTAL"})
APPROVER_ROLES = frozenset({"BILLING_ENGINEER", "ADMIN", "DIRECTOR"})
ITC_WINDOW_DAYS = 180


@dataclass(frozen=True)
class MatchResult:
    three_way_match_status: Optional[str]    # MATCHED | QTY_MISMATCH | RATE_MISMATCH | None (not applicable)
    qty_delta: Optional[Decimal]
    rate_delta: Optional[Decimal]
    amount_delta: Optional[Decimal]
    reasons: Tuple[str, ...]


NOT_APPLICABLE = MatchResult(None, None, None, None, ())


def requires_match(invoice_category: str) -> bool:
    if invoice_category not in ("MATERIAL", "RENTAL", "SUBCONTRACTOR", "SERVICE"):
        raise EngineError(f"unknown invoice_category {invoice_category!r}")
    return invoice_category in MATCHABLE_CATEGORIES


def gst_180_day_itc_due_date(invoice_date: date) -> date:
    """Input tax credit is reversed unless the vendor is paid within 180 days of the invoice date."""
    return invoice_date + timedelta(days=ITC_WINDOW_DAYS)


def _rate_and_amount(invoice_qty: Decimal, invoice_unit_rate: Decimal, invoice_amount: Decimal,
                     reference_rate: Decimal) -> Tuple[Decimal, Decimal, bool]:
    rate_delta = q2(invoice_unit_rate - reference_rate)
    amount_delta = q2(invoice_amount - q2(invoice_qty * invoice_unit_rate))
    return rate_delta, amount_delta, rate_delta != 0 or amount_delta != 0


def _verdict(qty_bad: bool, rate_bad: bool) -> str:
    return "QTY_MISMATCH" if qty_bad else ("RATE_MISMATCH" if rate_bad else "MATCHED")


def match_material_invoice(
    invoice_qty: Decimal,
    invoice_unit_rate: Decimal,
    invoice_amount: Decimal,
    received_qty_base_unit: Decimal,
    po_unit_rate: Decimal,
    po_qty: Decimal,
    prior_invoiced_qty: Decimal = ZERO,
) -> MatchResult:
    """invoice_qty is in the material's base_material_unit. received_qty_base_unit is what the
    gate challan put into stock (ZERO when no receipt exists for the challan)."""
    for name, v in (("invoice_qty", invoice_qty), ("invoice_unit_rate", invoice_unit_rate),
                    ("invoice_amount", invoice_amount), ("received_qty_base_unit", received_qty_base_unit),
                    ("po_unit_rate", po_unit_rate), ("po_qty", po_qty), ("prior_invoiced_qty", prior_invoiced_qty)):
        require_non_negative(name, v)
    reasons = []
    qty_delta = q3(invoice_qty - received_qty_base_unit)
    if received_qty_base_unit == 0:
        reasons.append("NO_RECEIPT_FOR_CHALLAN")
    elif qty_delta != 0:
        reasons.append("INVOICE_QTY_DIFFERS_FROM_CHALLAN")
    over_po = prior_invoiced_qty + invoice_qty > po_qty
    if over_po:
        reasons.append("EXCEEDS_PO_QTY")
    rate_delta, amount_delta, rate_bad = _rate_and_amount(invoice_qty, invoice_unit_rate, invoice_amount, po_unit_rate)
    if rate_delta != 0:
        reasons.append("RATE_DIFFERS_FROM_PO")
    if amount_delta != 0:
        reasons.append("AMOUNT_NOT_QTY_TIMES_RATE")
    qty_bad = qty_delta != 0 or received_qty_base_unit == 0 or over_po
    return MatchResult(_verdict(qty_bad, rate_bad), qty_delta, rate_delta, amount_delta, tuple(reasons))


def rental_billable_units(rental_billing_basis: str, meter_unit: str,
                          logs: Iterable[Tuple[date, Decimal, Decimal]]) -> Decimal:
    """Billable units logged for an asset. logs = (log_date, start_meter_reading, end_meter_reading).
    HOURLY: meter hours run; DAILY: distinct days logged; MONTHLY: distinct calendar months logged."""
    rows = list(logs)
    if rental_billing_basis == "HOURLY":
        if meter_unit != "HOURS":
            raise EngineError("HOURLY rental billing needs an HOURS meter")
        return q3(sum((end - start for _, start, end in rows), ZERO))
    if rental_billing_basis == "DAILY":
        return Decimal(len({d for d, _, _ in rows}))
    if rental_billing_basis == "MONTHLY":
        return Decimal(len({(d.year, d.month) for d, _, _ in rows}))
    raise EngineError(f"unknown rental_billing_basis {rental_billing_basis!r}")


def match_rental_invoice(
    invoice_qty: Decimal,
    invoice_unit_rate: Decimal,
    invoice_amount: Decimal,
    rental_rate: Decimal,
    logged_billable_units: Decimal,
    prior_invoiced_units: Decimal = ZERO,
) -> MatchResult:
    """Over-billing check: the invoice may not claim more units than the machinery logs show
    that have not already been invoiced. Under-billing is allowed (the vendor may bill later)."""
    for name, v in (("invoice_qty", invoice_qty), ("invoice_unit_rate", invoice_unit_rate),
                    ("invoice_amount", invoice_amount), ("rental_rate", rental_rate),
                    ("logged_billable_units", logged_billable_units), ("prior_invoiced_units", prior_invoiced_units)):
        require_non_negative(name, v)
    available = max(ZERO, logged_billable_units - prior_invoiced_units)
    qty_delta = q3(invoice_qty - available)       # > 0 means over-billed
    reasons = []
    qty_bad = qty_delta > 0
    if qty_bad:
        reasons.append("EXCEEDS_LOGGED_UNITS")
    rate_delta, amount_delta, rate_bad = _rate_and_amount(invoice_qty, invoice_unit_rate, invoice_amount, rental_rate)
    if rate_delta != 0:
        reasons.append("RATE_DIFFERS_FROM_RENTAL_RATE")
    if amount_delta != 0:
        reasons.append("AMOUNT_NOT_QTY_TIMES_RATE")
    return MatchResult(_verdict(qty_bad, rate_bad), qty_delta, rate_delta, amount_delta, tuple(reasons))


def check_invoice_approval(
    three_way_match_status: Optional[str],
    approver_role: str,
    approver_limit_inr: Decimal,
    invoice_total: Decimal,
    resolution_note: Optional[str],
) -> None:
    """Billing Engineer / Admin / Director may approve vendor invoices up to their approval_limit_inr.
    A QTY_MISMATCH / RATE_MISMATCH never auto-approves: it needs a written resolution_note."""
    require_non_negative("approver_limit_inr", approver_limit_inr)
    require_non_negative("invoice_total", invoice_total)
    if approver_role not in APPROVER_ROLES:
        raise ApprovalNotAuthorizedError(f"role {approver_role} cannot approve vendor invoices")
    if invoice_total > approver_limit_inr:
        raise ApprovalLimitExceededError(
            f"invoice total {invoice_total} exceeds approval_limit_inr {approver_limit_inr}: Director approval needed")
    if three_way_match_status in ("QTY_MISMATCH", "RATE_MISMATCH") and not (resolution_note or "").strip():
        raise MismatchUnresolvedError(
            f"{three_way_match_status}: approval is paused until a resolution_note is recorded")
