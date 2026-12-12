"""Executive MIS roll-ups: Actual Cost, receivables aging, gross margin and 180-day ITC alerts.

Pure and Decimal-only. Rows are duck-typed (attribute access) so DB rows and Pydantic models both work.
Cutover rule (CLAUDE.md #2): opening_actual_cost_spent is the Day-0 anchor and only activity strictly AFTER
cutover_date is added on top of it, so nothing is counted twice.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from app.engine.decimal_utils import ZERO, q2, require_decimal, require_non_negative, safe_div
from app.engine.errors import EngineError
from app.engine.evm import actual_cost

STANDARD_SHIFT_HOURS = Decimal(8)
COST_INVOICE_CATEGORIES = ("MATERIAL", "RENTAL", "SERVICE")   # SUBCONTRACTOR cost comes from the settlements
RECEIVABLE_STATUSES = ("SUBMITTED", "CERTIFIED")
BUCKETS = ("NOT_DUE", "1-30", "31-60", "61-90", "90+")


def _in_window(day: date, cutover: Optional[date], as_of: date) -> bool:
    return (cutover is None or day > cutover) and day <= as_of


# ---------------------------------------------------------------------------
# Actual Cost
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CostBreakdown:
    opening_actual_cost_spent: Decimal
    vendor_invoices: Decimal          # approved MATERIAL / RENTAL / SERVICE, taxable value
    subcontractor_settlements: Decimal
    in_house_labour: Decimal
    petty_cash: Decimal
    owned_plant: Decimal
    post_cutover_actual_cost: Decimal
    actual_cost: Decimal


def actual_cost_rollup(
    opening_actual_cost_spent: Decimal,
    cutover_date: Optional[date],
    as_of: date,
    invoices: Iterable,
    settlements: Iterable,
    attendance: Iterable,
    wage_rate_by_trade: Mapping[str, Decimal],
    petty_cash: Iterable,
    machinery_logs: Iterable,
    owned_daily_cost_by_asset: Mapping[str, Decimal],
) -> CostBreakdown:
    """AC = opening anchor + approved vendor invoices (excl. SUBCONTRACTOR) + subcontractor settlements
    + in-house daily-wage labour + site petty cash + owned plant.

    * invoices: invoice_category, invoice_approval_status, invoice_date, invoice_amount (taxable value).
    * settlements: period_end, gross_payable (each settlement is an increment; recoveries are negative).
    * attendance: attendance_date, employment_type, trade, morning_muster_headcount, shift_hours. Only
      IN_HOUSE_DAILY_WAGE rows cost money here; SUBCONTRACTOR crews are paid through settlements.
      Cost = muster headcount x standard_daily_wage_rate x shift_hours / 8 (per row, rounded to 0.01).
    * petty_cash: transaction_date, site_petty_cash_expense.
    * machinery_logs + owned_daily_cost_by_asset: owned_asset_daily_cost x distinct (asset, log_date) days.
      Rented plant is billed through RENTAL invoices, so it is not added again here.
    """
    require_non_negative("opening_actual_cost_spent", opening_actual_cost_spent)
    zero = q2(ZERO)

    vendor = zero
    for inv in invoices:
        if (inv.invoice_category in COST_INVOICE_CATEGORIES and inv.invoice_approval_status == "APPROVED"
                and _in_window(inv.invoice_date, cutover_date, as_of)):
            vendor += q2(require_decimal("invoice_amount", inv.invoice_amount))

    subs = zero
    for s in settlements:
        if _in_window(s.period_end, cutover_date, as_of):
            subs += q2(require_decimal("gross_payable", s.gross_payable))

    labour = zero
    for a in attendance:
        if a.employment_type != "IN_HOUSE_DAILY_WAGE" or not _in_window(a.attendance_date, cutover_date, as_of):
            continue
        if a.trade not in wage_rate_by_trade:
            raise EngineError(f"no standard_daily_wage_rate for trade {a.trade}")
        labour += q2(a.morning_muster_headcount * wage_rate_by_trade[a.trade]
                     * require_decimal("shift_hours", a.shift_hours) / STANDARD_SHIFT_HOURS)

    petty = zero
    for p in petty_cash:
        if _in_window(p.transaction_date, cutover_date, as_of):
            petty += q2(require_decimal("site_petty_cash_expense", p.site_petty_cash_expense))

    days = {(m.asset_id, m.log_date) for m in machinery_logs
            if m.asset_id in owned_daily_cost_by_asset and _in_window(m.log_date, cutover_date, as_of)}
    plant = zero
    for asset_id, _ in sorted(days):
        plant += q2(owned_daily_cost_by_asset[asset_id])

    post = vendor + subs + labour + petty + plant
    if post < 0:
        raise EngineError("post-cutover actual cost cannot be negative")
    return CostBreakdown(q2(opening_actual_cost_spent), vendor, subs, labour, petty, plant, post,
                         actual_cost(opening_actual_cost_spent, post))


# ---------------------------------------------------------------------------
# Receivables aging
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AgingLine:
    ra_bill_no: str
    net_receivable_amount: Decimal
    received_amount: Decimal
    outstanding: Decimal
    due_date: date
    overdue_days: int
    bucket: str


@dataclass(frozen=True)
class AgingResult:
    lines: Tuple[AgingLine, ...]
    buckets: Dict[str, Decimal]
    total_outstanding: Decimal
    overdue_receivables_aging: Decimal     # total outstanding past its due date


def bucket_for(overdue_days: int) -> str:
    if overdue_days <= 0:
        return "NOT_DUE"
    if overdue_days <= 30:
        return "1-30"
    if overdue_days <= 60:
        return "31-60"
    if overdue_days <= 90:
        return "61-90"
    return "90+"


def overdue_receivables_aging(bills: Iterable, received_by_bill: Mapping[str, Decimal],
                              client_payment_credit_days: int, as_of: date) -> AgingResult:
    """Outstanding = net_receivable_amount - bank receipts referencing the bill. A bill is due
    client_payment_credit_days after its client certification date (or its submission date until certified).
    DRAFT / DIRECTOR_APPROVED bills have not reached the client, so they are not receivables yet."""
    if client_payment_credit_days < 0:
        raise EngineError("client_payment_credit_days must be >= 0")
    buckets = {b: q2(ZERO) for b in BUCKETS}
    lines: List[AgingLine] = []
    for bill in sorted(bills, key=lambda b: b.ra_bill_no):
        if bill.ra_bill_approval_status not in RECEIVABLE_STATUSES:
            continue
        net = q2(require_decimal("net_receivable_amount", bill.net_receivable_amount))
        received = q2(received_by_bill.get(bill.ra_bill_no, ZERO))
        outstanding = net - received
        if outstanding <= 0:
            continue
        start = bill.client_certification_date or bill.ra_bill_submission_date
        if start is None:
            raise EngineError(f"RA bill {bill.ra_bill_no} has no submission or certification date")
        due = start + timedelta(days=client_payment_credit_days)
        overdue = (as_of - due).days
        bucket = bucket_for(overdue)
        buckets[bucket] += outstanding
        lines.append(AgingLine(bill.ra_bill_no, net, received, outstanding, due, overdue, bucket))
    total = sum((ln.outstanding for ln in lines), q2(ZERO))
    return AgingResult(tuple(lines), buckets, total, total - buckets["NOT_DUE"])


# ---------------------------------------------------------------------------
# Margin and ITC
# ---------------------------------------------------------------------------
def project_gross_margin_pct(executed_value: Decimal, ac: Decimal) -> Optional[Decimal]:
    """(executed contract value - actual cost) / executed value x 100, None before any work is executed."""
    require_non_negative("executed_value", executed_value)
    require_non_negative("ac", ac)
    ratio = safe_div((executed_value - ac) * 100, executed_value)
    return None if ratio is None else q2(ratio)


@dataclass(frozen=True)
class ItcAlert:
    vendor_invoice_no: str
    gst_180_day_itc_due_date: date
    days_left: int
    gst_amount: Decimal
    unpaid_amount: Decimal
    status: str            # DUE_SOON | OVERDUE


def itc_due_alerts(invoices: Iterable, paid_by_invoice_no: Mapping[str, Decimal], as_of: date,
                   window_days: int = 30) -> Tuple[ItcAlert, ...]:
    """Input tax credit is lost unless the vendor is paid within 180 days of the invoice date. Alert on every
    non-rejected invoice that is still unpaid and whose gst_180_day_itc_due_date is within window_days
    (DUE_SOON) or already passed (OVERDUE). Sorted by earliest due date."""
    if window_days < 0:
        raise EngineError("window_days must be >= 0")
    alerts = []
    for inv in invoices:
        if inv.invoice_approval_status == "REJECTED" or inv.gst_amount <= 0:
            continue
        total = q2(inv.invoice_amount + inv.gst_amount)
        unpaid = total - q2(paid_by_invoice_no.get(inv.vendor_invoice_no, ZERO))
        if unpaid <= 0:
            continue
        days_left = (inv.gst_180_day_itc_due_date - as_of).days
        if days_left > window_days:
            continue
        alerts.append(ItcAlert(inv.vendor_invoice_no, inv.gst_180_day_itc_due_date, days_left,
                               q2(inv.gst_amount), unpaid, "OVERDUE" if days_left < 0 else "DUE_SOON"))
    return tuple(sorted(alerts, key=lambda a: (a.gst_180_day_itc_due_date, a.vendor_invoice_no)))
