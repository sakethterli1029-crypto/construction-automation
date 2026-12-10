"""Earned Value (EVM) and Earned Schedule (ESM) health metrics.

BAC is a cost budget while the BOQ is priced at contract rates, so
EV = (executed contract value / contract_value) x BAC.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from app.engine.billing import executed_value
from app.engine.decimal_utils import HUNDRED, ZERO, q2, q4, require_non_negative, safe_div, site_date
from app.engine.measurement import SectionItemKey, signed_qty


def physical_qty_by_key(
    opening_rows: Iterable, emb_entries: Iterable, status_date: date
) -> Dict[SectionItemKey, Decimal]:
    """opening_executed_qty + non-rejected eMB up to status_date (HOLD_BILLING rows
    count: the work physically exists even though it cannot be billed yet).
    """
    totals = {(r.section_id, r.boq_item_code): r.opening_executed_qty for r in opening_rows}
    for e in emb_entries:
        if e.billing_engineer_emb_approval == "REJECTED" or site_date(e.timestamp) > status_date:
            continue
        key = (e.section_id, e.boq_item_code)
        totals[key] = totals.get(key, ZERO) + signed_qty(e.computed_qty, e.entry_type)
    return totals


def earned_value(
    project, boq_items: Iterable, opening_rows: Iterable, emb_entries: Iterable, status_date: date
) -> Decimal:
    value = executed_value(boq_items, physical_qty_by_key(opening_rows, emb_entries, status_date))
    return q2(value * project.budget_at_completion / project.contract_value)


def planned_value(s_curve: Sequence[Tuple[date, Decimal]], status_date: date) -> Decimal:
    value = q2(ZERO)
    for day, cumulative in s_curve:
        if day > status_date:
            break
        value = cumulative
    return value


def actual_cost(opening_actual_cost_spent: Decimal, post_cutover_actual_cost: Decimal) -> Decimal:
    require_non_negative("opening_actual_cost_spent", opening_actual_cost_spent)
    require_non_negative("post_cutover_actual_cost", post_cutover_actual_cost)
    return q2(opening_actual_cost_spent + post_cutover_actual_cost)


@dataclass(frozen=True)
class EvmMetrics:
    planned_value: Decimal
    earned_value: Decimal
    actual_cost: Decimal
    cost_variance: Decimal
    schedule_variance_cost: Decimal
    cost_performance_index: Optional[Decimal]
    schedule_performance_index_cost: Optional[Decimal]
    estimate_at_completion: Optional[Decimal]
    variance_at_completion: Optional[Decimal]


def compute_evm(pv: Decimal, ev: Decimal, ac: Decimal, budget_at_completion: Decimal) -> EvmMetrics:
    for name, value in (("pv", pv), ("ev", ev), ("ac", ac), ("budget_at_completion", budget_at_completion)):
        require_non_negative(name, value)
    cpi = safe_div(ev, ac)
    spi = safe_div(ev, pv)
    # EAC = BAC / CPI, rearranged so no rounded or truncated CPI enters it
    eac = None if ev == 0 or ac == 0 else q2(budget_at_completion * ac / ev)
    return EvmMetrics(
        planned_value=q2(pv),
        earned_value=q2(ev),
        actual_cost=q2(ac),
        cost_variance=q2(ev - ac),
        schedule_variance_cost=q2(ev - pv),
        cost_performance_index=None if cpi is None else q4(cpi),
        schedule_performance_index_cost=None if spi is None else q4(spi),
        estimate_at_completion=eac,
        variance_at_completion=None if eac is None else q2(budget_at_completion - eac),
    )


@dataclass(frozen=True)
class EsmMetrics:
    actual_time_days: int
    earned_schedule_days: Decimal
    schedule_variance_days: Decimal
    time_performance_index: Optional[Decimal]
    independent_estimate_at_completion_days: Optional[Decimal]
    projected_delay_days: Optional[Decimal]


def earned_schedule(s_curve: Sequence[Tuple[date, Decimal]], ev: Decimal, start_date: date) -> Decimal:
    """Days (unrounded) at which the baseline planned to have earned `ev`:
    C + (EV - PV_C) / (PV_C+1 - PV_C), where C is the last day with PV <= EV.
    """
    require_non_negative("ev", ev)
    points: List[Tuple[int, Decimal]] = [(0, ZERO)]
    if s_curve:
        lead_in = (s_curve[0][0] - start_date).days
        points += [(d, ZERO) for d in range(1, lead_in + 1)]
        points += [((day - start_date).days + 1, value) for day, value in s_curve]
    c = max(i for i, (_, value) in enumerate(points) if value <= ev)
    day_c, pv_c = points[c]
    if c == len(points) - 1:
        return Decimal(day_c)
    return Decimal(day_c) + (ev - pv_c) / (points[c + 1][1] - pv_c)


def compute_earned_schedule(
    s_curve: Sequence[Tuple[date, Decimal]],
    ev: Decimal,
    start_date: date,
    status_date: date,
    planned_duration_days: int,
) -> EsmMetrics:
    at = max(0, (status_date - start_date).days + 1)
    es = earned_schedule(s_curve, ev, start_date)
    spi_t = safe_div(es, Decimal(at))
    # IEAC(t) = PD / SPI(t) = PD x AT / ES
    ieac = None if es == 0 or at == 0 else Decimal(planned_duration_days) * at / es
    return EsmMetrics(
        actual_time_days=at,
        earned_schedule_days=q2(es),
        schedule_variance_days=q2(es - at),
        time_performance_index=None if spi_t is None else q4(spi_t),
        independent_estimate_at_completion_days=None if ieac is None else q2(ieac),
        projected_delay_days=None if ieac is None else q2(ieac - planned_duration_days),
    )


def wbs_pct_complete(
    wbs_activity,
    project,
    boq_items: Iterable,
    opening_rows: Iterable,
    emb_entries: Iterable,
    status_date: date,
) -> Optional[Decimal]:
    """Earned value of the activity / its planned_value_curve, capped at 100.

    Limitation: opening quantities are held per section + BOQ item, not per WBS,
    so they are credited only to the activity whose (section_id, boq_item_code)
    matches; opening work on a package's other items is not attributed.
    """
    opening = [
        r for r in opening_rows
        if (r.section_id, r.boq_item_code) == (wbs_activity.section_id, wbs_activity.boq_item_code)
    ]
    tagged = [e for e in emb_entries if e.wbs_code == wbs_activity.wbs_code]
    ev = earned_value(project, boq_items, opening, tagged, status_date)
    ratio = safe_div(ev * HUNDRED, wbs_activity.planned_value_curve)
    return None if ratio is None else q2(min(HUNDRED, max(ZERO, ratio)))
