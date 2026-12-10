"""Deterministic measurement-line quantity (Nos x L x B x D), Decimal only.

A line multiplies whichever of count_or_raw_qty / length_m / breadth_m /
depth_or_height_m are present (standard MB practice: Nos x L x B x D, or a raw
quantity). The sign of ADD / DEDUCT is applied by the cumulative ledger,
never here. Slice 2 extends this with IS-1200 rules and ceiling validation.
"""
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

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
