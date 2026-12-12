"""Subcontractor settlement: payable work capped by client-billable quantity, advance recovery, headcount.

verified_work_qty (cumulative, per BOQ item) = max(0, min(the subcontractor's APPROVED+READY eMB
net quantity, the item's client-billable quantity)). HOLD_BILLING, PENDING and REJECTED eMB rows
never count (same rule as the RA bill). Each settlement pays only the increment over what earlier
settlements already paid, so a later hold produces a negative (recovery) line.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, Mapping, Optional, Tuple

from app.engine.decimal_utils import ZERO, pct_of, q2, q3, require_decimal, require_non_negative
from app.engine.errors import EngineError
from app.engine.measurement import billable_qty_by_item


@dataclass(frozen=True)
class SettlementLine:
    boq_item_code: str
    verified_work_qty: Decimal       # increment paid in this settlement (may be negative)
    piece_rate: Decimal
    line_amount: Decimal


@dataclass(frozen=True)
class SettlementResult:
    subcontractor_id: str
    lines: Tuple[SettlementLine, ...]
    verified_work_qty: Decimal       # sum of the line increments (mixed units; informational)
    gross_payable: Decimal
    advance_deducted: Decimal
    net_payable: Decimal
    muster_vs_allocated_headcount_variance: int


def subcontractor_net_qty_by_item(emb_entries: Iterable, subcontractor_id: str, as_of: date,
                                  after: Optional[date] = None) -> Dict[str, Decimal]:
    return billable_qty_by_item((e for e in emb_entries if e.subcontractor_id == subcontractor_id), as_of, after)


def headcount_variance(morning_muster_total: int, wbs_allocated_total: int) -> int:
    """muster_vs_allocated_headcount_variance: people who mustered minus people allocated to a WBS.
    Positive = mustered crew not allocated to any activity (idle / unrecorded)."""
    if morning_muster_total < 0 or wbs_allocated_total < 0:
        raise EngineError("headcounts must be >= 0")
    return morning_muster_total - wbs_allocated_total


def compute_settlement(
    subcontractor_id: str,
    sub_net_qty_by_item: Mapping[str, Decimal],
    client_billable_qty_by_item: Mapping[str, Decimal],
    previously_settled_qty_by_item: Mapping[str, Decimal],
    piece_rates: Mapping[str, Decimal],
    advance_recovery_pct: Decimal,
    advance_outstanding: Decimal,
    morning_muster_total: int,
    wbs_allocated_total: int,
) -> SettlementResult:
    require_decimal("advance_recovery_pct", advance_recovery_pct)
    require_non_negative("advance_outstanding", advance_outstanding)
    lines = []
    for code in sorted(set(sub_net_qty_by_item) | set(previously_settled_qty_by_item)):
        sub_qty = sub_net_qty_by_item.get(code, ZERO)
        cap = client_billable_qty_by_item.get(code, ZERO)
        verified_cumulative = max(ZERO, min(sub_qty, cap))
        increment = q3(verified_cumulative - previously_settled_qty_by_item.get(code, ZERO))
        if increment == 0:
            continue
        if code not in piece_rates:
            raise EngineError(f"no piece_rate for {subcontractor_id} on {code}")
        rate = require_non_negative("piece_rate", piece_rates[code])
        lines.append(SettlementLine(code, increment, rate, q2(increment * rate)))
    gross = sum((ln.line_amount for ln in lines), q2(ZERO))
    advance = q2(ZERO) if gross <= 0 else min(q2(pct_of(gross, advance_recovery_pct)), q2(advance_outstanding))
    return SettlementResult(
        subcontractor_id=subcontractor_id,
        lines=tuple(lines),
        verified_work_qty=q3(sum((ln.verified_work_qty for ln in lines), ZERO)),
        gross_payable=gross,
        advance_deducted=advance,
        net_payable=gross - advance,
        muster_vs_allocated_headcount_variance=headcount_variance(morning_muster_total, wbs_allocated_total),
    )
