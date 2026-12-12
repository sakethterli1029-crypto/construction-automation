"""Phase 2 QA/QC: cube-test pass/fail, the billing-hold decision and reminder dates.

CLAUDE.md workflow rule #4: if compressive_strength_mpa < target_characteristic_strength_mpa
the linked eMB rows flip to HOLD_BILLING. Decision (Slice 4A): only the FINAL test age
(the last entry of test_intervals_days, normally 28 days) can hold billing; an early-age
result is recorded and may raise an informational early_age_low_flag but never holds.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Sequence, Tuple

from app.engine.decimal_utils import ZERO, pct_of, q2, require_decimal, require_non_negative
from app.engine.errors import EngineError

# Informational only: a 7-day cube is normally ~65% of the characteristic strength.
EARLY_AGE_EXPECTED_PCT = Decimal(65)
STRUCTURAL_PREFIX = "RCC-"


@dataclass(frozen=True)
class CubeResult:
    pass_fail_status: str          # PASS | FAIL (FAIL only at the final age, below target)
    holds_billing: bool
    early_age_low_flag: bool
    is_final_age: bool
    shortfall_mpa: Decimal         # target - strength when below target, else 0


def _check_intervals(test_intervals_days: Sequence[int]) -> Tuple[int, ...]:
    days = tuple(test_intervals_days)
    if not days or any(not isinstance(d, int) or isinstance(d, bool) or d <= 0 for d in days):
        raise EngineError("test_intervals_days must be a non-empty list of positive whole days")
    if list(days) != sorted(set(days)):
        raise EngineError("test_intervals_days must be strictly increasing")
    return days


def cube_result_status(
    compressive_strength_mpa: Decimal,
    target_characteristic_strength_mpa: Decimal,
    cube_test_age_days: int,
    test_intervals_days: Sequence[int],
    early_age_expected_pct: Decimal = EARLY_AGE_EXPECTED_PCT,
) -> CubeResult:
    require_non_negative("compressive_strength_mpa", compressive_strength_mpa)
    require_decimal("target_characteristic_strength_mpa", target_characteristic_strength_mpa)
    require_non_negative("early_age_expected_pct", early_age_expected_pct)
    if target_characteristic_strength_mpa <= 0:
        raise EngineError("target_characteristic_strength_mpa must be > 0")
    if not isinstance(cube_test_age_days, int) or isinstance(cube_test_age_days, bool) or cube_test_age_days <= 0:
        raise EngineError("cube_test_age_days must be a positive whole number")
    final_age = _check_intervals(test_intervals_days)[-1]
    is_final = cube_test_age_days >= final_age
    below = compressive_strength_mpa < target_characteristic_strength_mpa
    shortfall = q2(target_characteristic_strength_mpa - compressive_strength_mpa) if below else q2(ZERO)
    if is_final:
        return CubeResult("FAIL" if below else "PASS", below, False, True, shortfall)
    early_low = compressive_strength_mpa < pct_of(target_characteristic_strength_mpa, early_age_expected_pct)
    return CubeResult("PASS", False, early_low, False, shortfall)


def cube_reminder_dates(pour_date: date, test_intervals_days: Sequence[int]) -> Tuple[Tuple[int, date], ...]:
    """(test_age_days, due_date) for every ITP interval: Day 7, Day 28, ..."""
    return tuple((d, pour_date + timedelta(days=d)) for d in _check_intervals(test_intervals_days))


def requires_pour_batch(boq_item_code: str) -> bool:
    """Every confirmed structural concrete entry (RCC-*) gets a pour_batch_id."""
    return boq_item_code.startswith(STRUCTURAL_PREFIX)
