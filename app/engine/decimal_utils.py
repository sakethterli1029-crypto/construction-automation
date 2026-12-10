"""Shared Decimal helpers for the deterministic engine.

Rounding is ROUND_HALF_UP everywhere: money 0.01, quantities 0.001,
percentages and day counts 0.01, performance indices 0.0001. Ratios are carried
unrounded and only the final output is quantized. Binary floats raise TypeError.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal
from typing import Optional

ZERO = Decimal(0)
HUNDRED = Decimal(100)
MONEY_QUANTUM = Decimal("0.01")
QTY_QUANTUM = Decimal("0.001")
INDEX_QUANTUM = Decimal("0.0001")

IST = timezone(timedelta(hours=5, minutes=30))

_SQRT_CONTEXT = Context(prec=28, rounding=ROUND_HALF_UP)


def require_decimal(name: str, value) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError(f"{name} must be Decimal, got {type(value).__name__}")
    return value


def require_non_negative(name: str, value) -> Decimal:
    if require_decimal(name, value) < 0:
        raise ValueError(f"{name} must be >= 0")
    return value


def q2(x: Decimal) -> Decimal:
    """Money (rupee/paise), percentages and day counts."""
    return require_decimal("value", x).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def q3(x: Decimal) -> Decimal:
    """Quantities."""
    return require_decimal("value", x).quantize(QTY_QUANTUM, rounding=ROUND_HALF_UP)


def q4(x: Decimal) -> Decimal:
    """Performance indices."""
    return require_decimal("value", x).quantize(INDEX_QUANTUM, rounding=ROUND_HALF_UP)


def pct_of(base: Decimal, pct: Decimal) -> Decimal:
    """pct percent of base, UNROUNDED."""
    return require_decimal("base", base) * require_decimal("pct", pct) / HUNDRED


def safe_div(numerator: Decimal, denominator: Decimal) -> Optional[Decimal]:
    """Unrounded quotient, or None when the denominator is zero."""
    require_decimal("numerator", numerator)
    if require_decimal("denominator", denominator) == 0:
        return None
    return numerator / denominator


def floor_int(x: Decimal) -> int:
    return int(require_decimal("value", x).to_integral_value(rounding=ROUND_FLOOR))


def decimal_sqrt(x: Decimal) -> Decimal:
    return require_non_negative("value", x).sqrt(_SQRT_CONTEXT)


def site_date(ts: datetime) -> date:
    """Calendar date on site (IST) for a timestamp; naive values are taken as IST."""
    return ts.date() if ts.tzinfo is None else ts.astimezone(IST).date()
