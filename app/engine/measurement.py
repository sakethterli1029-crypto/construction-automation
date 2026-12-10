"""Deterministic measurement-line quantity (Nos x L x B x D), Decimal only.

A line multiplies whichever of count_or_raw_qty / length_m / breadth_m /
depth_or_height_m are present (standard MB practice: Nos x L x B x D, or a raw
quantity). The sign of ADD / DEDUCT is applied by the cumulative ledger,
never inside compute_line_qty. The IS-1200 ADD / DEDUCT ledger, section ceiling
validation and billable quantities follow below it.
"""
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, Mapping, Optional, Tuple
from uuid import UUID

from app.engine.decimal_utils import HUNDRED, ZERO, q2, q3, require_non_negative, safe_div, site_date
from app.engine.errors import NegativeCumulativeQtyError, SectionCeilingBreachError

QTY_QUANTUM = Decimal("0.001")


def compute_line_qty(
    length_m: Optional[Decimal] = None,
    breadth_m: Optional[Decimal] = None,
    depth_or_height_m: Optional[Decimal] = None,
    count_or_raw_qty: Optional[Decimal] = None,
) -> Decimal:
    factors = [v for v in (count_or_raw_qty, length_m, breadth_m, depth_or_height_m) if v is not None]
    if not factors:
        raise ValueError("at least one measurement factor is required")
    product = Decimal(1)
    for v in factors:
        if not isinstance(v, Decimal):
            raise TypeError(f"measurement factors must be Decimal, got {type(v).__name__}")
        if v < 0:
            raise ValueError("measurement factors must be >= 0")
        product *= v
    return product.quantize(QTY_QUANTUM, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# IS-1200 ADD / DEDUCT ledger, section ceilings, billable quantities
# ---------------------------------------------------------------------------
ENTRY_SIGN = {"ADD": Decimal(1), "DEDUCT": Decimal(-1)}
SectionItemKey = Tuple[str, str]  # (section_id, boq_item_code)


def signed_qty(computed_qty: Decimal, entry_type: str) -> Decimal:
    """DEDUCT rows (IS-1200 openings) subtract; ADD rows add."""
    require_non_negative("computed_qty", computed_qty)
    if entry_type not in ENTRY_SIGN:
        raise ValueError(f"entry_type must be ADD or DEDUCT, got {entry_type!r}")
    return computed_qty * ENTRY_SIGN[entry_type]


@dataclass(frozen=True)
class MeasurementCheck:
    computed_qty: Decimal
    signed_qty: Decimal
    cumulative_qty: Decimal
    section_allocated_qty_ceiling: Decimal
    headroom_qty: Decimal  # negative when breached
    breach: bool


def check_measurement(
    prior_cumulative_qty: Decimal,
    computed_qty: Decimal,
    entry_type: str,
    section_allocated_qty_ceiling: Decimal,
    *,
    reject_breach: bool = True,
    context: str = "",
) -> MeasurementCheck:
    """Apply one measurement on top of the prior cumulative (opening qty included).

    reject_breach=True raises on a ceiling breach; False returns it flagged.
    A cumulative below zero is always rejected.
    """
    require_non_negative("prior_cumulative_qty", prior_cumulative_qty)
    require_non_negative("section_allocated_qty_ceiling", section_allocated_qty_ceiling)
    delta = signed_qty(computed_qty, entry_type)
    cumulative = q3(prior_cumulative_qty + delta)
    if cumulative < 0:
        raise NegativeCumulativeQtyError(
            f"DEDUCT of {computed_qty} exceeds executed quantity {prior_cumulative_qty}"
            + (f" for {context}" if context else "")
        )
    breach = cumulative > section_allocated_qty_ceiling
    if breach and reject_breach:
        raise SectionCeilingBreachError(cumulative, section_allocated_qty_ceiling, context)
    return MeasurementCheck(
        computed_qty=computed_qty,
        signed_qty=delta,
        cumulative_qty=cumulative,
        section_allocated_qty_ceiling=section_allocated_qty_ceiling,
        headroom_qty=section_allocated_qty_ceiling - cumulative,
        breach=breach,
    )


@dataclass(frozen=True)
class EmbCumulatives:
    by_entry: Dict[UUID, Decimal]          # emb_entry_id -> cumulative_qty after that row
    by_key: Dict[SectionItemKey, Decimal]  # (section_id, boq_item_code) -> latest cumulative_qty


def build_emb_cumulatives(
    cutover_section_rows: Iterable, allocations: Iterable, emb_entries: Iterable
) -> EmbCumulatives:
    """Replay eMB rows in timestamp order on top of opening_executed_qty.

    Inputs must belong to one project. REJECTED rows are ignored; HOLD_BILLING
    rows still count (the work physically exists and consumes the ceiling).
    """
    by_key: Dict[SectionItemKey, Decimal] = {
        (r.section_id, r.boq_item_code): r.opening_executed_qty for r in cutover_section_rows
    }
    ceilings = {(a.section_id, a.boq_item_code): a.section_allocated_qty_ceiling for a in allocations}
    by_entry: Dict[UUID, Decimal] = {}
    for e in sorted(emb_entries, key=lambda r: (r.timestamp, str(r.emb_entry_id))):
        if e.billing_engineer_emb_approval == "REJECTED":
            continue
        key = (e.section_id, e.boq_item_code)
        if key not in ceilings:
            raise ValueError(f"no section_allocated_qty_ceiling for {key}")
        check = check_measurement(
            by_key.get(key, ZERO), e.computed_qty, e.entry_type, ceilings[key], context=f"{key[0]} / {key[1]}"
        )
        by_key[key] = check.cumulative_qty
        by_entry[e.emb_entry_id] = check.cumulative_qty
    return EmbCumulatives(by_entry=by_entry, by_key=by_key)


def billable_qty_by_item(emb_entries: Iterable, as_of: date, after: Optional[date] = None) -> Dict[str, Decimal]:
    """Net post-cutover quantity per boq_item_code that may be billed.

    Only APPROVED + READY rows dated <= as_of (and > after, the cutover_date,
    when given). HOLD_BILLING, PENDING and REJECTED rows are excluded. Opening
    quantities are never part of this figure.
    """
    totals: Dict[str, Decimal] = {}
    for e in emb_entries:
        day = site_date(e.timestamp)
        if (
            e.billing_engineer_emb_approval != "APPROVED"
            or e.billing_hold_status != "READY"
            or day > as_of
            or (after is not None and day <= after)
        ):
            continue
        totals[e.boq_item_code] = totals.get(e.boq_item_code, ZERO) + signed_qty(e.computed_qty, e.entry_type)
    return totals


def section_pct_complete(
    section_id: str,
    cumulative_qty_by_key: Mapping[SectionItemKey, Decimal],
    allocations: Iterable,
    boq_items: Iterable,
) -> Optional[Decimal]:
    """Value-weighted: sum(cumulative x unit_rate) / sum(ceiling x unit_rate) x 100."""
    rates = {i.boq_item_code: i.unit_rate for i in boq_items}
    done = total = ZERO
    for a in allocations:
        if a.section_id != section_id:
            continue
        rate = rates[a.boq_item_code]
        total += a.section_allocated_qty_ceiling * rate
        done += cumulative_qty_by_key.get((a.section_id, a.boq_item_code), ZERO) * rate
    ratio = safe_div(done * HUNDRED, total)
    return None if ratio is None else q2(ratio)
