"""Line-by-line eMB reconciliation of one RA bill (pure, Decimal only; no LLM, no I/O).

Attribution rule (deterministic): an eMB row is *included* in a bill when it is APPROVED + READY, post-cutover,
dated after the previous counted bill's as_of (or the cutover date for the first bill) and on/before this bill's
as_of. APPROVED rows flagged HOLD_BILLING dated after the cutover and on/before as_of are *held*.
The stored bill lines stay the source of truth for the abstract; item_reconciliation shows any variance (for
example an eMB row approved late with an earlier date, or released from a hold after the previous bill).
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.engine.decimal_utils import ZERO, q2, q3, site_date
from app.engine.measurement import signed_qty


@dataclass(frozen=True)
class EmbLine:
    emb_entry_id: object
    day: date
    section_id: str
    wbs_code: Optional[str]
    boq_item_code: str
    entry_type: str
    unit: str
    signed_qty: Decimal
    unit_rate: Decimal
    amount: Decimal              # exact signed_qty x unit_rate (display rounds with q2)
    previous_qty: Decimal        # section + item cumulative (opening included) before this row
    cumulative_qty: Decimal      # section + item cumulative after this row, as stored on the eMB row
    pour_batch_id: object = None


def to_line(e, unit_rate: Decimal) -> EmbLine:
    qty = signed_qty(e.computed_qty, e.entry_type)
    return EmbLine(e.emb_entry_id, site_date(e.timestamp), e.section_id, e.wbs_code, e.boq_item_code, e.entry_type,
                   e.unit, qty, unit_rate, qty * unit_rate, e.cumulative_qty - qty, e.cumulative_qty,
                   getattr(e, "pour_batch_id", None))


def window_lower_bound(cutover_date: Optional[date], previous_as_of: Sequence[date]) -> Optional[date]:
    """Rows dated on/before this day belong to the cutover anchor or an earlier bill."""
    bounds = [d for d in (cutover_date, *previous_as_of) if d is not None]
    return max(bounds) if bounds else None


def partition_emb(emb_entries: Iterable, unit_rates: Mapping[str, Decimal], as_of: date,
                  cutover_date: Optional[date], window_after: Optional[date]) -> Tuple[List[EmbLine], List[EmbLine]]:
    """(included, held), each ordered by date then entry id."""
    included: List[EmbLine] = []
    held: List[EmbLine] = []
    for e in emb_entries:
        if e.billing_engineer_emb_approval != "APPROVED":
            continue
        day = site_date(e.timestamp)
        if day > as_of or (cutover_date is not None and day <= cutover_date):
            continue
        if e.billing_hold_status == "HOLD_BILLING":
            held.append(to_line(e, unit_rates[e.boq_item_code]))
        elif e.billing_hold_status == "READY" and (window_after is None or day > window_after):
            included.append(to_line(e, unit_rates[e.boq_item_code]))
    key = lambda line: (line.day, str(line.emb_entry_id))
    return sorted(included, key=key), sorted(held, key=key)


def item_reconciliation(included: Sequence[EmbLine], bill_lines: Iterable) -> List[dict]:
    """Per BOQ item: eMB rows rolled up vs the stored RA bill line."""
    qty: Dict[str, Decimal] = {}
    amount: Dict[str, Decimal] = {}
    for line in included:
        qty[line.boq_item_code] = qty.get(line.boq_item_code, ZERO) + line.signed_qty
        amount[line.boq_item_code] = amount.get(line.boq_item_code, ZERO) + line.amount
    billed = {ln.boq_item_code: ln for ln in bill_lines}
    out = []
    for code in sorted(set(qty) | set(billed)):
        in_qty, in_amt = q3(qty.get(code, ZERO)), q2(amount.get(code, ZERO))
        b_qty = billed[code].qty if code in billed else q3(ZERO)
        b_amt = billed[code].amount if code in billed else q2(ZERO)
        out.append({"boq_item_code": code, "included_qty": in_qty, "bill_qty": b_qty,
                    "variance_qty": q3(b_qty - in_qty), "included_amount": in_amt, "bill_amount": b_amt,
                    "variance_amount": q2(b_amt - in_amt), "matches": in_qty == b_qty and in_amt == b_amt})
    return out


def item_summary(bill_lines: Iterable, boq_by_code: Mapping[str, object], opening_qty: Mapping[str, Decimal],
                 previous_qty: Mapping[str, Decimal]) -> List[dict]:
    """Measurement-book summary per BOQ item: opening + previous bills + current = cumulative (billed basis)."""
    out = []
    for ln in sorted(bill_lines, key=lambda x: x.boq_item_code):
        item = boq_by_code[ln.boq_item_code]
        opening = q3(opening_qty.get(ln.boq_item_code, ZERO))
        previous = q3(previous_qty.get(ln.boq_item_code, ZERO))
        out.append({"boq_item_code": ln.boq_item_code, "item_description": item.item_description, "unit": item.unit,
                    "opening_qty": opening, "previous_bills_qty": previous, "current_qty": ln.qty,
                    "cumulative_qty": q3(opening + previous + ln.qty), "unit_rate": ln.unit_rate,
                    "amount": ln.amount, "gst_slab": ln.gst_slab})
    return out


def hold_reason(pour_batch_id, checks_by_pour: Mapping[object, Sequence[dict]]) -> str:
    """Why a row is on HOLD_BILLING, from the linked QA/QC checks only (nothing is guessed)."""
    if pour_batch_id is None:
        return "Held (HOLD_BILLING) with no pour batch linked; no QA/QC record explains it."
    fails = [c for c in checks_by_pour.get(pour_batch_id, ()) if c["pass_fail_status"] == "FAIL"]
    if not fails:
        return "Held (HOLD_BILLING); no failed QA/QC check is on file for this pour."
    c = fails[0]
    state = "closed, awaiting release" if c["ncr_closure_signoff"] else "open until a Director signs the closure"
    strength = ""
    if c["compressive_strength_mpa"] is not None and c["target_characteristic_strength_mpa"] is not None:
        strength = (f": {c['compressive_strength_mpa']} MPa < target {c['target_characteristic_strength_mpa']} MPa"
                    f" at {c['cube_test_age_days']} days")
    return f"Failed cube test{strength}. NCR {c['ncr_id']} {state}."
