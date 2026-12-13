"""Executive dashboard read models. Read-only assembly: every number comes from app.engine (Decimal, no LLM)."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Dict, List, Optional

from app.db import fetch_all, fetch_one
from app.engine.billing import executed_value, unbilled_work_value
from app.engine.decimal_utils import ZERO, q2
from app.engine.evm import (
    compute_earned_schedule, compute_evm, earned_value, physical_qty_by_key, planned_value, wbs_pct_complete,
)
from app.engine.fuel import fuel_efficiency
from app.engine.inventory import wastage_variance
from app.engine.mis import actual_cost_rollup, itc_due_alerts, overdue_receivables_aging, project_gross_margin_pct
from app.engine.schedule import baseline_s_curve_pv, critical_path
from app.engine.treasury import (
    BankInstrument, active_bg_exposure, available_bg_headroom, cc_od_utilization_pct, locked_retention_balance,
)
from app.services.ledger_rows import cutover_date, one, rows
from app.services.stock_status import load_stock_status


def _project(conn, project_id: str):
    project = one(conn, "SELECT * FROM public.projects WHERE project_id = %s", (project_id,))
    if project is None:
        raise LookupError(f"project {project_id} not found")
    return project


def cost_breakdown(conn, project_id: str, as_of: date):
    cutover = one(conn, "SELECT * FROM public.cutover_project_baseline WHERE project_id = %s", (project_id,))
    project = _project(conn, project_id)
    wages = {w.trade: w.standard_daily_wage_rate for w in rows(conn, "trade_wage_rates", project_id)}
    assets = {a["asset_id"]: a["owned_asset_daily_cost"] for a in fetch_all(
        conn, "SELECT asset_id, owned_asset_daily_cost FROM public.machinery_assets "
              "WHERE entity_or_division_id = %s AND ownership_type = 'owned'", (project.entity_or_division_id,))}
    return actual_cost_rollup(
        cutover.opening_actual_cost_spent if cutover else ZERO, cutover.cutover_date if cutover else None, as_of,
        rows(conn, "vendor_invoices", project_id), rows(conn, "subcontractor_settlements", project_id),
        rows(conn, "attendance_register", project_id), wages, rows(conn, "site_petty_cash_expenses", project_id),
        rows(conn, "machinery_logs", project_id), assets)


def project_health(conn, project_id: str, as_of: date) -> dict:
    project = _project(conn, project_id)
    boq = rows(conn, "master_boq", project_id)
    opening = rows(conn, "cutover_section_boq_baseline", project_id)
    emb = rows(conn, "emb_entries", project_id)
    activities = rows(conn, "wbs_activities", project_id)
    deps = rows(conn, "wbs_dependencies", project_id)

    s_curve = baseline_s_curve_pv(activities)
    pv = planned_value(s_curve, as_of)
    ev = earned_value(project, boq, opening, emb, as_of)
    costs = cost_breakdown(conn, project_id, as_of)
    evm = compute_evm(pv, ev, costs.actual_cost, project.budget_at_completion)
    esm = compute_earned_schedule(s_curve, ev, project.start_date, as_of, project.planned_duration_days)
    executed = executed_value(boq, physical_qty_by_key(opening, emb, as_of))

    cpm = critical_path(activities, deps, project.start_date) if activities else {}
    by_code = {a.wbs_code: a for a in activities}
    schedule = []
    for code, r in cpm.items():
        pct = wbs_pct_complete(by_code[code], project, boq, opening, emb, as_of)
        planned_done = as_of >= r.early_finish
        late = r.is_critical_path and planned_done and (pct is None or pct < 100)
        schedule.append({
            "wbs_code": code, "activity_name": by_code[code].activity_name, "duration_days": r.duration_days,
            "early_start": r.early_start, "early_finish": r.early_finish, "late_start": r.late_start,
            "late_finish": r.late_finish, "total_float_days": r.total_float_days,
            "is_critical_path": r.is_critical_path, "pct_complete": pct, "slippage_alert_flag": late})
    return {
        "project_id": project_id, "as_of": as_of, "budget_at_completion": project.budget_at_completion,
        "contract_value": project.contract_value, "executed_contract_value": executed,
        "planned_value": evm.planned_value, "earned_value": evm.earned_value, "actual_cost": evm.actual_cost,
        "cost_variance": evm.cost_variance, "schedule_variance_cost": evm.schedule_variance_cost,
        "cost_performance_index": evm.cost_performance_index,
        "schedule_performance_index_cost": evm.schedule_performance_index_cost,
        "estimate_at_completion": evm.estimate_at_completion, "variance_at_completion": evm.variance_at_completion,
        "actual_time_days": esm.actual_time_days, "earned_schedule_days": esm.earned_schedule_days,
        "schedule_variance_days": esm.schedule_variance_days, "time_performance_index": esm.time_performance_index,
        "independent_estimate_at_completion_days": esm.independent_estimate_at_completion_days,
        "projected_delay_days": esm.projected_delay_days,
        "cost_breakdown": {
            "opening_actual_cost_spent": costs.opening_actual_cost_spent, "vendor_invoices": costs.vendor_invoices,
            "subcontractor_settlements": costs.subcontractor_settlements, "in_house_labour": costs.in_house_labour,
            "petty_cash": costs.petty_cash, "owned_plant": costs.owned_plant,
            "post_cutover_actual_cost": costs.post_cutover_actual_cost},
        "gross_margin_pct": project_gross_margin_pct(executed, costs.actual_cost),
        "schedule": schedule,
        "updated_critical_path_tasks": [t["wbs_code"] for t in schedule if t["is_critical_path"]],
        "slippage_alert_flag": any(t["slippage_alert_flag"] for t in schedule),
    }


def s_curve(conn, project_id: str, as_of: date) -> dict:
    """Cumulative PV per baseline day and the EV / AC points at the status date."""
    project = _project(conn, project_id)
    curve = baseline_s_curve_pv(rows(conn, "wbs_activities", project_id))
    health = project_health(conn, project_id, as_of)
    return {"project_id": project_id, "as_of": as_of, "start_date": project.start_date,
            "budget_at_completion": project.budget_at_completion,
            "planned_value": [{"date": d, "value": v} for d, v in curve],
            "status": {"planned_value": health["planned_value"], "earned_value": health["earned_value"],
                       "actual_cost": health["actual_cost"]}}


def stock_monitor(conn, project_id: str, as_of: date) -> dict:
    stock = []
    for m in fetch_all(conn, "SELECT material_code, material_name, base_material_unit FROM public.materials "
                             "WHERE project_id = %s ORDER BY material_code", (project_id,)):
        s = load_stock_status(conn, project_id, m["material_code"], as_of)
        stock.append({"material_name": m["material_name"], "base_material_unit": m["base_material_unit"], **vars(s)})
    stock.sort(key=lambda r: (not r["rol_breach_alert_flag"], r["order_by_date"] or date.max, r["material_code"]))
    return {"project_id": project_id, "as_of": as_of, "materials": stock,
            "wastage": wastage(conn, project_id), "fuel": fuel(conn, project_id)}


def wastage(conn, project_id: str) -> List[dict]:
    norms = rows(conn, "material_consumption_norms", project_id)
    emb = rows(conn, "emb_entries", project_id)
    issues = rows(conn, "material_issues", project_id)
    out = []
    for code in sorted({n.material_code for n in norms}):
        w = wastage_variance(code, norms, emb, issues)
        out.append(dict(vars(w)))
    return out


def fuel(conn, project_id: str) -> List[dict]:
    assets = {a["asset_id"]: a for a in fetch_all(conn, "SELECT a.* FROM public.machinery_assets a JOIN public.projects p "
                                                         "USING (entity_or_division_id) WHERE p.project_id = %s",
                                                  (project_id,))}
    out = []
    for log in fetch_all(conn, "SELECT * FROM public.machinery_logs WHERE project_id = %s ORDER BY log_date, asset_id",
                         (project_id,)):
        a = assets[log["asset_id"]]
        f = fuel_efficiency(a["meter_unit"], log["start_meter_reading"], log["end_meter_reading"],
                            log["diesel_issued_liters"], a["standard_fuel_liters_per_hour"], a["standard_km_per_liter"])
        out.append({"log_id": log["log_id"], "log_date": log["log_date"], "asset_id": log["asset_id"],
                    "asset_name": a["asset_name"], "meter_unit": f.meter_unit, "meter_delta": f.meter_delta,
                    "diesel_issued_liters": log["diesel_issued_liters"], "fuel_liters_per_hour": f.fuel_liters_per_hour,
                    "fuel_km_per_liter": f.fuel_km_per_liter, "fuel_anomaly_flag": f.fuel_anomaly_flag})
    return out


def treasury_view(conn, project_id: str, as_of: date) -> dict:
    project = _project(conn, project_id)
    boq = rows(conn, "master_boq", project_id)
    opening = rows(conn, "cutover_section_boq_baseline", project_id)
    emb = rows(conn, "emb_entries", project_id)
    cutover = one(conn, "SELECT * FROM public.cutover_project_baseline WHERE project_id = %s", (project_id,))
    limits = one(conn, "SELECT * FROM public.entity_credit_limits WHERE entity_or_division_id = %s",
                 (project.entity_or_division_id,))
    bills = fetch_all(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s ORDER BY as_of, ra_bill_no",
                      (project_id,))
    counted = [b for b in bills if b["ra_bill_approval_status"] in ("DIRECTOR_APPROVED", "SUBMITTED", "CERTIFIED")]
    billed = (cutover.opening_billed_amount if cutover else ZERO) + sum((b["current_bill_gross_amount"] for b in counted), ZERO)
    qty = physical_qty_by_key(opening, emb, as_of)
    unbilled = unbilled_work_value(boq, qty, billed)
    tx = rows(conn, "treasury_transactions", project_id, "transaction_date <= %s", (as_of,))
    released = [t.retention_released_amount for t in tx if t.retention_released_amount > 0]
    retention = locked_retention_balance(cutover.opening_locked_retention if cutover else ZERO,
                                         [b["retention_deduction"] for b in counted], released)
    instruments = [BankInstrument(i["bg_or_emd_id"], i["instrument_type"], i["amount"], i["issue_date"],
                                  i["expiry_date"], i["status"]) for i in fetch_all(
        conn, "SELECT * FROM public.bank_instruments WHERE entity_or_division_id = %s",
        (project.entity_or_division_id,))]
    exposure = active_bg_exposure(instruments, as_of)
    drawn = sum((t.cc_od_drawn_amount for t in tx), ZERO)
    receipts: Dict[str, Decimal] = {}
    for t in tx:
        if t.bank_receipt_amount > 0:
            receipts[t.reference_doc_no] = receipts.get(t.reference_doc_no, ZERO) + t.bank_receipt_amount
    aging = overdue_receivables_aging(rows(conn, "ra_bills", project_id), receipts,
                                      project.client_payment_credit_days, as_of)
    paid: Dict[str, Decimal] = {}
    for t in tx:
        if t.bank_payment_amount > 0:
            paid[t.reference_doc_no] = paid.get(t.reference_doc_no, ZERO) + t.bank_payment_amount
    itc = itc_due_alerts(rows(conn, "vendor_invoices", project_id), paid, as_of)
    costs = cost_breakdown(conn, project_id, as_of)
    executed = executed_value(boq, qty)
    return {
        "project_id": project_id, "as_of": as_of, "cumulative_billed_amount": q2(billed),
        "unbilled_work_value": unbilled, "locked_retention_balance": retention,
        "active_bg_exposure": exposure,
        "available_bg_headroom": available_bg_headroom(limits.sanctioned_bg_limit, exposure) if limits else None,
        "sanctioned_bg_limit": limits.sanctioned_bg_limit if limits else None,
        "cc_od_drawn_amount": q2(drawn),
        "sanctioned_cc_od_limit": limits.sanctioned_cc_od_limit if limits else None,
        "cc_od_utilization_pct": cc_od_utilization_pct(drawn, limits.sanctioned_cc_od_limit) if limits else None,
        "overdue_receivables_aging": aging.overdue_receivables_aging,
        "total_outstanding_receivable": aging.total_outstanding,
        "aging_buckets": dict(aging.buckets), "aging_lines": [vars(x) for x in aging.lines],
        "itc_alerts": [vars(a) for a in itc], "gross_margin_pct": project_gross_margin_pct(executed, costs.actual_cost),
        "ra_bills": bills,
    }


def list_settlements(conn, project_id: str) -> List[dict]:
    return fetch_all(conn, "SELECT * FROM public.subcontractor_settlements WHERE project_id = %s "
                           "ORDER BY period_end, settlement_id", (project_id,))
