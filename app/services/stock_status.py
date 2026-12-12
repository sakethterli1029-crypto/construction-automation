"""Stock position and dynamic ROL for one material, computed by app.engine."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.db import fetch_all, fetch_one
from app.engine.decimal_utils import ZERO
from app.engine.inventory import current_site_stock_qty
from app.engine.stock_control import (
    DynamicStockStatus, actual_vendor_lead_time_days, dynamic_stock_status, open_po_pending_qty,
    rolling_avg_daily_consumption,
)


def _rows(conn, table: str, project_id: str) -> list:
    return [SimpleNamespace(**r)
            for r in fetch_all(conn, f"SELECT * FROM public.{table} WHERE project_id = %s", (project_id,))]


def _approved_pos(conn, project_id: str) -> list:
    """Only APPROVED purchase orders count as stock on order (a PO awaiting approval must never suppress an ROL alert)."""
    return [SimpleNamespace(**r) for r in fetch_all(
        conn, "SELECT * FROM public.purchase_orders WHERE project_id = %s AND po_approval_status = 'APPROVED'",
        (project_id,))]


def _approved_po_lines(conn, project_id: str) -> list:
    return [SimpleNamespace(**r) for r in fetch_all(conn, """
        SELECT l.* FROM public.purchase_order_lines l
        JOIN public.purchase_orders p USING (project_id, po_number)
        WHERE l.project_id = %s AND p.po_approval_status = 'APPROVED'""", (project_id,))]


def _opening_stock(conn, project_id: str, material_code: str) -> Decimal:
    row = fetch_one(conn, """SELECT opening_stock_qty FROM public.cutover_material_baseline
                             WHERE project_id = %s AND material_code = %s""", (project_id, material_code))
    return row["opening_stock_qty"] if row else ZERO


def site_stock(conn, project_id: str, material_code: str) -> Decimal:
    """current_site_stock_qty from the locked ledgers (may be negative if issues
    were approved before their receipts)."""
    return current_site_stock_qty(material_code, _opening_stock(conn, project_id, material_code),
                                  _rows(conn, "material_receipts", project_id),
                                  _rows(conn, "material_issues", project_id))


def load_stock_status(conn, project_id: str, material_code: str, as_of: date) -> DynamicStockStatus:
    """ROL status with in-transit (open PO) suppression."""
    material = SimpleNamespace(**fetch_one(
        conn, "SELECT * FROM public.materials WHERE project_id = %s AND material_code = %s",
        (project_id, material_code)))
    receipts = _rows(conn, "material_receipts", project_id)
    issues = _rows(conn, "material_issues", project_id)
    po_lines = _approved_po_lines(conn, project_id)
    start = fetch_one(conn, """SELECT p.start_date, c.cutover_date FROM public.projects p
                               LEFT JOIN public.cutover_project_baseline c USING (project_id)
                               WHERE p.project_id = %s""", (project_id,))
    since = max(d for d in (start["start_date"], start["cutover_date"]) if d is not None)
    return dynamic_stock_status(
        material,
        max(ZERO, site_stock(conn, project_id, material_code)),
        open_po_pending_qty(material_code, po_lines, receipts),
        rolling_avg_daily_consumption(material_code, issues, as_of, since, material.planned_avg_daily_consumption),
        actual_vendor_lead_time_days(material_code, _approved_pos(conn, project_id), po_lines,
                                     receipts, material.avg_lead_time_days),
        as_of,
    )
