"""Deterministic unit normalization into base_material_unit (CLAUDE.md rule #3).

Pure Decimal arithmetic; floats are rejected. Slice 2 builds the full ledger
and wastage engine on top of this.
"""
from decimal import ROUND_HALF_UP, Decimal

QTY_QUANTUM = Decimal("0.001")


def _require_decimal(name: str, value) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be Decimal, got {type(value).__name__}")
    return value


def normalize_to_base_unit(qty: Decimal, unit_conversion_factor: Decimal) -> Decimal:
    """qty (in from_unit) x factor -> base-unit quantity, rounded HALF_UP to 0.001."""
    qty = _require_decimal("qty", qty)
    factor = _require_decimal("unit_conversion_factor", unit_conversion_factor)
    if qty < 0:
        raise ValueError("qty must be >= 0")
    if factor <= 0:
        raise ValueError("unit_conversion_factor must be > 0")
    return (qty * factor).quantize(QTY_QUANTUM, rounding=ROUND_HALF_UP)
