"""Critical Path Method over the WBS DAG, and the planned value S-curve.

Day offsets from project start, inclusive: finish = start + duration - 1.
  FS: ES >= EF(pred) + 1 + lag
  SS: ES >= ES(pred) + lag
  FF: EF >= EF(pred) + lag
No activity starts before the project start date.
"""
from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, List, Tuple

from app.engine.decimal_utils import ZERO, q2
from app.engine.errors import ScheduleCycleError


@dataclass(frozen=True)
class CpmResult:
    wbs_code: str
    duration_days: int
    early_start: date
    early_finish: date
    late_start: date
    late_finish: date
    total_float_days: int
    is_critical_path: bool


def _duration(activity) -> int:
    return (activity.planned_end_date - activity.planned_start_date).days + 1


def critical_path(activities: Iterable, dependencies: Iterable, project_start: date) -> Dict[str, CpmResult]:
    """Durations come from planned_start_date / planned_end_date. Results are in topological order."""
    duration = {a.wbs_code: _duration(a) for a in activities}
    preds: Dict[str, List[Tuple[str, str, int]]] = {code: [] for code in duration}
    succs: Dict[str, List[Tuple[str, str, int]]] = {code: [] for code in duration}
    for d in dependencies:
        if d.wbs_code not in duration or d.predecessor_wbs_code not in duration:
            raise ValueError(f"dependency references unknown wbs_code: {d.predecessor_wbs_code} -> {d.wbs_code}")
        preds[d.wbs_code].append((d.predecessor_wbs_code, d.dependency_type, d.lag_days))
        succs[d.predecessor_wbs_code].append((d.wbs_code, d.dependency_type, d.lag_days))

    waiting = {code: len(p) for code, p in preds.items()}
    ready = deque(sorted(code for code, n in waiting.items() if n == 0))
    order: List[str] = []
    while ready:
        code = ready.popleft()
        order.append(code)
        for succ, _, _ in succs[code]:
            waiting[succ] -= 1
            if waiting[succ] == 0:
                ready.append(succ)
    if len(order) != len(duration):
        stuck = sorted(set(duration) - set(order))
        raise ScheduleCycleError(f"WBS dependency cycle involving: {', '.join(stuck)}")

    es: Dict[str, int] = {}
    ef: Dict[str, int] = {}
    for code in order:
        start = 0
        for pred, kind, lag in preds[code]:
            if kind == "FS":
                start = max(start, ef[pred] + 1 + lag)
            elif kind == "SS":
                start = max(start, es[pred] + lag)
            else:  # FF
                start = max(start, ef[pred] + lag - duration[code] + 1)
        es[code], ef[code] = start, start + duration[code] - 1

    project_finish = max(ef.values(), default=0)
    ls: Dict[str, int] = {}
    lf: Dict[str, int] = {}
    for code in reversed(order):
        finish = project_finish
        for succ, kind, lag in succs[code]:
            if kind == "FS":
                finish = min(finish, ls[succ] - 1 - lag)
            elif kind == "SS":
                finish = min(finish, ls[succ] - lag + duration[code] - 1)
            else:  # FF
                finish = min(finish, lf[succ] - lag)
        lf[code], ls[code] = finish, finish - duration[code] + 1

    def day(offset: int) -> date:
        return project_start + timedelta(days=offset)

    return {
        code: CpmResult(
            code, duration[code], day(es[code]), day(ef[code]), day(ls[code]), day(lf[code]),
            ls[code] - es[code], ls[code] == es[code],
        )
        for code in order
    }


def baseline_s_curve_pv(activities: Iterable) -> List[Tuple[date, Decimal]]:
    """Cumulative planned value per calendar day, from the first planned start to
    the last planned finish. Each activity's planned_value_curve is spread evenly
    over its days; the final value equals the sum of planned_value_curve (= BAC).
    """
    activities = list(activities)
    if not activities:
        return []
    first = min(a.planned_start_date for a in activities)
    last = max(a.planned_end_date for a in activities)
    daily = [ZERO] * ((last - first).days + 1)
    for a in activities:
        n = _duration(a)
        offset = (a.planned_start_date - first).days
        previous = ZERO
        for k in range(1, n + 1):
            # rounding the running total keeps every step >= 0 and ends exactly on the activity PV
            running = q2(a.planned_value_curve * k / n)
            daily[offset + k - 1] += running - previous
            previous = running
    curve, total = [], q2(ZERO)
    for i, amount in enumerate(daily):
        total += amount
        curve.append((first + timedelta(days=i), total))
    return curve
