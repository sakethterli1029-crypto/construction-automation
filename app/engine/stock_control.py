"""ABC classification, EOQ, safety stock and reorder level (baseline and dynamic).

safety stock = max(safety_stock_days x avg_daily,
                   max_daily_consumption x max_lead_time_days - avg_daily x lead_time), floor 0
ROL          = avg_daily x lead_time + safety stock
EOQ          = sqrt(2 x annual demand x ordering_cost_per_po / annual holding cost per unit)

Baseline uses planned_avg_daily_consumption and avg_lead_time_days; dynamic uses
rolling_avg_daily_consumption and actual_vendor_lead_time_days.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, Iterable, Optional

from app.engine.decimal_utils import (
    HUNDRED, ZERO, decimal_sqrt, floor_int, pct_of, q2, q3, require_non_negative, safe_div, site_date,
)

ABC_A_LIMIT_PCT = Decimal(70)
ABC_B_LIMIT_PCT = Decimal(90)
DAYS_PER_YEAR = Decimal(365)
ROLLING_WINDOW_DAYS = 14


@dataclass(frozen=True)
class AbcResult:
    material_code: str
    estimated_spend: Decimal
    cumulative_spend_share_pct: Decimal
    abc_category: str
    priority_tier: str


def priority_tier(abc_category: str, criticality_priority_flag: str) -> str:
    if abc_category == "A" or criticality_priority_flag == "HIGH":
        return "P1"
    if abc_category == "B" or criticality_priority_flag == "MEDIUM":
        return "P2"
    return "P3"


def abc_classification(materials: Iterable) -> Dict[str, AbcResult]:
    """Rank by total_project_estimated_qty x unit_purchase_price (ties: material_code).

    A: cumulative share <= 70%, B: <= 90%, C: the rest. The item that crosses a
    boundary falls into the lower class. Returned in rank order.
    """
    ranked = sorted(
        ((q2(m.total_project_estimated_qty * m.unit_purchase_price), m) for m in materials),
        key=lambda pair: (-pair[0], pair[1].material_code),
    )
    total = sum((spend for spend, _ in ranked), ZERO)
    results: Dict[str, AbcResult] = {}
    running = ZERO
    for spend, m in ranked:
        running += spend
        share = running * HUNDRED / total if total else HUNDRED
        category = "A" if share <= ABC_A_LIMIT_PCT else "B" if share <= ABC_B_LIMIT_PCT else "C"
        results[m.material_code] = AbcResult(
            m.material_code, spend, q2(share), category, priority_tier(category, m.criticality_priority_flag)
        )
    return results


def annual_holding_cost_per_unit(material) -> Decimal:
    if material.holding_cost_per_unit_period is not None:
        return material.holding_cost_per_unit_period
    return pct_of(material.unit_purchase_price, material.carrying_cost_pct)


def economic_order_qty(
    annual_demand: Decimal, ordering_cost_per_po: Decimal, holding_cost: Decimal
) -> Optional[Decimal]:
    """None when holding cost is zero (EOQ is undefined; order the MOQ)."""
    require_non_negative("annual_demand", annual_demand)
    require_non_negative("ordering_cost_per_po", ordering_cost_per_po)
    require_non_negative("holding_cost", holding_cost)
    if holding_cost == 0:
        return None
    return q3(decimal_sqrt(2 * annual_demand * ordering_cost_per_po / holding_cost))


def safety_stock_qty(
    avg_daily_consumption: Decimal,
    lead_time_days: Decimal,
    safety_stock_days: Decimal,
    max_daily_consumption: Decimal,
    max_lead_time_days: Decimal,
) -> Decimal:
    """The larger of the days-based and the max-minus-average figures, floored at 0."""
    for name, value in (
        ("avg_daily_consumption", avg_daily_consumption), ("lead_time_days", lead_time_days),
        ("safety_stock_days", safety_stock_days), ("max_daily_consumption", max_daily_consumption),
        ("max_lead_time_days", max_lead_time_days),
    ):
        require_non_negative(name, value)
    days_based = safety_stock_days * avg_daily_consumption
    max_min = max_daily_consumption * max_lead_time_days - avg_daily_consumption * lead_time_days
    return q3(max(days_based, max_min, ZERO))


def reorder_level(avg_daily_consumption: Decimal, lead_time_days: Decimal, safety_stock: Decimal) -> Decimal:
    require_non_negative("avg_daily_consumption", avg_daily_consumption)
    require_non_negative("lead_time_days", lead_time_days)
    require_non_negative("safety_stock", safety_stock)
    return q3(avg_daily_consumption * lead_time_days + safety_stock)


@dataclass(frozen=True)
class BaselineStockControl:
    material_code: str
    baseline_safety_stock_qty: Decimal
    baseline_reorder_level_rol: Decimal
    baseline_economic_order_qty_eoq: Optional[Decimal]
    optimal_order_interval_days: Optional[Decimal]


def baseline_stock_controls(material, planned_duration_days: int) -> BaselineStockControl:
    avg = material.planned_avg_daily_consumption
    safety = safety_stock_qty(
        avg, material.avg_lead_time_days, material.safety_stock_days,
        material.max_daily_consumption, material.max_lead_time_days,
    )
    annual_demand = material.total_project_estimated_qty * DAYS_PER_YEAR / Decimal(planned_duration_days)
    eoq = economic_order_qty(annual_demand, material.ordering_cost_per_po, annual_holding_cost_per_unit(material))
    interval = None if eoq is None else safe_div(eoq, avg)
    return BaselineStockControl(
        material.material_code,
        safety,
        reorder_level(avg, material.avg_lead_time_days, safety),
        eoq,
        None if interval is None else q2(interval),
    )


def rolling_avg_daily_consumption(
    material_code: str,
    issues: Iterable,
    as_of: date,
    since: date,
    planned_avg_daily_consumption: Decimal,
    window_days: int = ROLLING_WINDOW_DAYS,
) -> Decimal:
    """Issues in the trailing window / days in the window.

    The window never starts before `since` (the later of start_date and
    cutover_date). With no issue history at all it falls back to the planned figure.
    """
    require_non_negative("planned_avg_daily_consumption", planned_avg_daily_consumption)
    history = [
        (site_date(i.timestamp), i.issued_qty_base_unit)
        for i in issues
        if i.material_code == material_code and since <= site_date(i.timestamp) <= as_of
    ]
    if not history:
        return planned_avg_daily_consumption
    window_start = max(since, as_of - timedelta(days=window_days - 1))
    used = sum((qty for day, qty in history if day >= window_start), ZERO)
    return q3(used / Decimal((as_of - window_start).days + 1))


def actual_vendor_lead_time_days(
    material_code: str,
    purchase_orders: Iterable,
    po_lines: Iterable,
    receipts: Iterable,
    avg_lead_time_days: Decimal,
    as_of: Optional[date] = None,
) -> Decimal:
    """Mean of (first receipt date - po_date) over PO lines with a delivery;
    avg_lead_time_days when nothing has been delivered yet.
    """
    require_non_negative("avg_lead_time_days", avg_lead_time_days)
    po_dates = {p.po_number: p.po_date for p in purchase_orders}
    receipts = list(receipts)
    leads = []
    for line in po_lines:
        if line.material_code != material_code:
            continue
        days = [
            site_date(r.delivery_timestamp)
            for r in receipts
            if r.po_number == line.po_number and r.material_code == material_code
            and (as_of is None or site_date(r.delivery_timestamp) <= as_of)
        ]
        if days:
            lead = (min(days) - po_dates[line.po_number]).days
            if lead >= 0:
                leads.append(Decimal(lead))
    if not leads:
        return avg_lead_time_days
    return q2(sum(leads, ZERO) / Decimal(len(leads)))


def open_po_pending_qty(
    material_code: str, po_lines: Iterable, receipts: Iterable, as_of: Optional[date] = None
) -> Decimal:
    """Ordered but not yet received, per PO line (over-delivery on one PO never
    offsets another). po_qty is held in base_material_unit.
    """
    receipts = list(receipts)
    pending = ZERO
    for line in po_lines:
        if line.material_code != material_code:
            continue
        received = sum(
            (
                r.received_qty_base_unit for r in receipts
                if r.po_number == line.po_number and r.material_code == material_code
                and (as_of is None or site_date(r.delivery_timestamp) <= as_of)
            ),
            ZERO,
        )
        pending += max(ZERO, line.po_qty - received)
    return q3(pending)


@dataclass(frozen=True)
class DynamicStockStatus:
    material_code: str
    current_site_stock_qty: Decimal
    open_po_pending_qty: Decimal
    rolling_avg_daily_consumption: Decimal
    actual_vendor_lead_time_days: Decimal
    dynamic_safety_stock_qty: Decimal
    dynamic_reorder_level_rol: Decimal
    dynamic_economic_order_qty_eoq: Optional[Decimal]
    days_of_stock_remaining: Optional[Decimal]
    expected_stockout_date: Optional[date]
    order_by_date: Optional[date]
    rol_breach_alert_flag: bool
    recommended_order_qty: Decimal


def dynamic_stock_status(
    material,
    current_site_stock_qty: Decimal,
    open_po_pending_qty: Decimal,
    rolling_avg_daily_consumption: Decimal,
    actual_vendor_lead_time_days: Decimal,
    as_of: date,
) -> DynamicStockStatus:
    """In-transit suppression: the alert compares stock PLUS open PO qty with the ROL.

    days_of_stock_remaining and expected_stockout_date describe the site shelf
    only. order_by_date is when stock + open PO is projected to reach the ROL.
    """
    require_non_negative("current_site_stock_qty", current_site_stock_qty)
    require_non_negative("open_po_pending_qty", open_po_pending_qty)
    avg, lead = rolling_avg_daily_consumption, actual_vendor_lead_time_days
    safety = safety_stock_qty(
        avg, lead, material.safety_stock_days, material.max_daily_consumption, material.max_lead_time_days
    )
    rol = reorder_level(avg, lead, safety)
    eoq = economic_order_qty(
        avg * DAYS_PER_YEAR, material.ordering_cost_per_po, annual_holding_cost_per_unit(material)
    )
    position = current_site_stock_qty + open_po_pending_qty
    alert = position <= rol

    days = safe_div(current_site_stock_qty, avg)
    stockout = order_by = None
    if days is not None:
        stockout = as_of + timedelta(days=floor_int(days))
        order_by = as_of + timedelta(days=max(0, floor_int((position - rol) / avg)))

    recommended = ZERO
    if alert:
        recommended = max(eoq or ZERO, material.min_order_qty_moq)
        if material.site_storage_capacity_limit is not None:
            recommended = min(recommended, max(ZERO, material.site_storage_capacity_limit - position))

    return DynamicStockStatus(
        material_code=material.material_code,
        current_site_stock_qty=current_site_stock_qty,
        open_po_pending_qty=open_po_pending_qty,
        rolling_avg_daily_consumption=avg,
        actual_vendor_lead_time_days=lead,
        dynamic_safety_stock_qty=safety,
        dynamic_reorder_level_rol=rol,
        dynamic_economic_order_qty_eoq=eoq,
        days_of_stock_remaining=None if days is None else q2(days),
        expected_stockout_date=stockout,
        order_by_date=order_by,
        rol_breach_alert_flag=alert,
        recommended_order_qty=q3(recommended),
    )
