"""Stock ledger and theoretical-vs-actual wastage. All quantities in base_material_unit."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, Mapping, Optional, Tuple

from app.engine.decimal_utils import HUNDRED, ZERO, q2, q3, require_non_negative, safe_div, site_date
from app.engine.errors import UnknownUnitError
from app.engine.measurement import signed_qty
from app.engine.units import normalize_to_base_unit

WEIGHBRIDGE_UNIT = "KG"


def conversions_for(material_code: str, conversion_rows: Iterable) -> Dict[str, Decimal]:
    return {r.from_unit: r.unit_conversion_factor for r in conversion_rows if r.material_code == material_code}


def normalize_movement(
    conversions: Mapping[str, Decimal],
    qty: Optional[Decimal] = None,
    unit: Optional[str] = None,
    weighbridge_net_weight: Optional[Decimal] = None,
) -> Tuple[Decimal, Decimal]:
    """Return (unit_conversion_factor, base-unit qty) for a receipt or an issue.

    qty (qty_received / qty_issued_or_consumed) wins when present; otherwise the
    weighbridge_net_weight is used, which is always in KG.
    """
    if qty is None:
        if weighbridge_net_weight is None:
            raise ValueError("qty or weighbridge_net_weight is required")
        qty, unit = weighbridge_net_weight, WEIGHBRIDGE_UNIT
    if unit not in conversions:
        raise UnknownUnitError(f"no unit_conversion_factor for unit {unit!r}")
    factor = conversions[unit]
    return factor, normalize_to_base_unit(qty, factor)


def current_site_stock_qty(
    material_code: str,
    opening_stock_qty: Decimal,
    receipts: Iterable,
    issues: Iterable,
    as_of: Optional[date] = None,
) -> Decimal:
    """opening_stock_qty (cutover anchor, else 0) + receipts - issues."""
    require_non_negative("opening_stock_qty", opening_stock_qty)
    stock = opening_stock_qty
    for r in receipts:
        if r.material_code == material_code and (as_of is None or site_date(r.delivery_timestamp) <= as_of):
            stock += r.received_qty_base_unit
    for i in issues:
        if i.material_code == material_code and (as_of is None or site_date(i.timestamp) <= as_of):
            stock -= i.issued_qty_base_unit
    return q3(stock)


@dataclass(frozen=True)
class WastageVariance:
    material_code: str
    theoretical_consumption_qty: Decimal
    actual_consumption_qty: Decimal
    wastage_variance_qty: Decimal
    wastage_variance_pct: Optional[Decimal]   # None when theoretical is zero
    allowable_wastage_pct: Optional[Decimal]  # weighted by theoretical qty
    wastage_breach_flag: bool


def wastage_variance(
    material_code: str,
    norms: Iterable,
    emb_entries: Iterable,
    issues: Iterable,
    section_id: Optional[str] = None,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> WastageVariance:
    """Compare material issued against what the measured work should have consumed."""
    norm_by_item = {n.boq_item_code: n for n in norms if n.material_code == material_code}

    def in_scope(row) -> bool:
        day = site_date(row.timestamp)
        return (
            (section_id is None or row.section_id == section_id)
            and (start is None or day >= start)
            and (end is None or day <= end)
        )

    theoretical = allowed = ZERO
    for e in emb_entries:
        norm = norm_by_item.get(e.boq_item_code)
        if norm is None or e.billing_engineer_emb_approval == "REJECTED" or not in_scope(e):
            continue
        used = signed_qty(e.computed_qty, e.entry_type) * norm.theoretical_qty_per_unit_work
        theoretical += used
        allowed += used * norm.allowable_wastage_pct
    actual = sum((i.issued_qty_base_unit for i in issues if i.material_code == material_code and in_scope(i)), ZERO)

    theoretical_q, actual_q = q3(theoretical), q3(actual)
    variance = actual_q - theoretical_q
    if theoretical_q > 0:
        raw_pct = variance * HUNDRED / theoretical_q
        allowable_raw = safe_div(allowed, theoretical)
        breach = raw_pct > allowable_raw
        pct, allowable = q2(raw_pct), q2(allowable_raw)
    else:
        pct, allowable, breach = None, None, actual_q > 0
    return WastageVariance(material_code, theoretical_q, actual_q, variance, pct, allowable, breach)
