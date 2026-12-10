"""Retention, bank guarantee headroom and CC/OD utilization."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional

from app.engine.decimal_utils import HUNDRED, ZERO, q2, require_decimal, require_non_negative, safe_div


@dataclass(frozen=True)
class BankInstrument:
    """Bank Guarantees & EMDs input row (no table until a later slice)."""

    bg_or_emd_id: str
    instrument_type: str  # BG / EMD / FSD
    amount: Decimal
    issue_date: date
    expiry_date: date
    status: str  # ACTIVE / RELEASED

    def __post_init__(self):
        require_non_negative("amount", self.amount)
        if self.instrument_type not in ("BG", "EMD", "FSD"):
            raise ValueError("instrument_type must be BG, EMD or FSD")
        if self.status not in ("ACTIVE", "RELEASED"):
            raise ValueError("status must be ACTIVE or RELEASED")


def locked_retention_balance(
    opening_locked_retention: Decimal,
    retention_deductions: Iterable[Decimal],
    retention_released_amounts: Iterable[Decimal] = (),
) -> Decimal:
    """opening_locked_retention + retention deducted since - retention_released_amount."""
    total = require_non_negative("opening_locked_retention", opening_locked_retention)
    for d in retention_deductions:
        total += require_decimal("retention_deduction", d)  # negative on a recovery bill
    for r in retention_released_amounts:
        total -= require_non_negative("retention_released_amount", r)
    if total < 0:
        raise ValueError("retention released exceeds retention locked")
    return q2(total)


def active_bg_exposure(instruments: Iterable[BankInstrument], as_of: date) -> Decimal:
    """ACTIVE instruments that have not expired on as_of."""
    return q2(sum((i.amount for i in instruments if i.status == "ACTIVE" and i.expiry_date >= as_of), ZERO))


def available_bg_headroom(sanctioned_bg_limit: Decimal, active_exposure: Decimal) -> Decimal:
    """Negative when exposure exceeds the sanctioned limit."""
    require_non_negative("sanctioned_bg_limit", sanctioned_bg_limit)
    require_non_negative("active_exposure", active_exposure)
    return q2(sanctioned_bg_limit - active_exposure)


def cc_od_utilization_pct(cc_od_drawn_amount: Decimal, sanctioned_cc_od_limit: Decimal) -> Optional[Decimal]:
    require_non_negative("cc_od_drawn_amount", cc_od_drawn_amount)
    require_non_negative("sanctioned_cc_od_limit", sanctioned_cc_od_limit)
    ratio = safe_div(cc_od_drawn_amount * HUNDRED, sanctioned_cc_od_limit)
    return None if ratio is None else q2(ratio)
