"""Vendor invoices: category-aware 3-way match, ITC due date and approval (CLAUDE.md rule #3).

MATERIAL invoices are matched against the PO line and the gate-challan receipts; RENTAL invoices against
the asset's rental_rate and its logged billable units. SUBCONTRACTOR / SERVICE invoices have no challan and
no match (three_way_match_status stays NULL), so they never raise a false missing-challan failure.
All arithmetic is in app.engine.invoice_match; approval authority is checked against approval_limit_inr.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import ZERO
from app.engine.errors import ApprovalNotAuthorizedError, EngineError
from app.engine.invoice_match import (
    APPROVER_ROLES, check_invoice_approval, gst_180_day_itc_due_date, match_material_invoice, match_rental_invoice,
    rental_billable_units, requires_match,
)
from app.models.commercial import VendorInvoice


def _match_material(conn, project_id, vendor_id, po_number, challan_no, material_code, qty, rate, amount):
    po = fetch_one(conn, """SELECT l.po_qty, l.po_unit_rate FROM public.purchase_order_lines l
                            JOIN public.purchase_orders p USING (project_id, po_number)
                            WHERE l.project_id = %s AND l.po_number = %s AND l.material_code = %s
                              AND p.po_approval_status = 'APPROVED'""",
                   (project_id, po_number, material_code))
    if po is None:
        raise EngineError(f"PO {po_number} has no approved line for material {material_code}")
    received = fetch_one(conn, """SELECT COALESCE(SUM(received_qty_base_unit), 0) AS qty FROM public.material_receipts
                                  WHERE project_id = %s AND vendor_id = %s AND challan_no = %s
                                    AND material_code = %s""", (project_id, vendor_id, challan_no, material_code))
    prior = fetch_one(conn, """SELECT COALESCE(SUM(invoice_qty), 0) AS qty FROM public.vendor_invoices
                               WHERE project_id = %s AND po_number = %s AND material_code = %s
                                 AND invoice_category = 'MATERIAL' AND invoice_approval_status <> 'REJECTED'""",
                      (project_id, po_number, material_code))
    return match_material_invoice(qty, rate, amount, received["qty"], po["po_unit_rate"], po["po_qty"], prior["qty"])


def _match_rental(conn, project_id, asset_id, qty, rate, amount):
    asset = fetch_one(conn, "SELECT * FROM public.machinery_assets WHERE asset_id = %s", (asset_id,))
    if asset is None or asset["ownership_type"] != "rented":
        raise EngineError(f"{asset_id} is not a rented asset")
    logs = fetch_all(conn, """SELECT log_date, start_meter_reading, end_meter_reading FROM public.machinery_logs
                              WHERE project_id = %s AND asset_id = %s""", (project_id, asset_id))
    units = rental_billable_units(asset["rental_billing_basis"], asset["meter_unit"],
                                  [(r["log_date"], r["start_meter_reading"], r["end_meter_reading"]) for r in logs])
    prior = fetch_one(conn, """SELECT COALESCE(SUM(invoice_qty), 0) AS qty FROM public.vendor_invoices
                               WHERE project_id = %s AND asset_id = %s AND invoice_category = 'RENTAL'
                                 AND invoice_approval_status <> 'REJECTED'""", (project_id, asset_id))
    return match_rental_invoice(qty, rate, amount, asset["rental_rate"], units, prior["qty"])


def record_vendor_invoice(conn, recorder_user_id: UUID, project_id: str, vendor_id: str, vendor_invoice_no: str,
                          invoice_category: str, invoice_date: date, invoice_amount: Decimal, gst_amount: Decimal,
                          po_number: Optional[str] = None, challan_no: Optional[str] = None,
                          asset_id: Optional[str] = None, subcontractor_id: Optional[str] = None,
                          material_code: Optional[str] = None, invoice_qty: Optional[Decimal] = None,
                          vendor_quote_rates: Optional[Decimal] = None) -> VendorInvoice:
    """Runs the category-appropriate match, stamps gst_180_day_itc_due_date and stores the invoice as PENDING.
    invoice_qty is in the material's base_material_unit (or the rental billing unit)."""
    result = None
    with conn.transaction():
        if requires_match(invoice_category):
            if invoice_category == "MATERIAL":
                missing = [n for n, v in (("po_number", po_number), ("challan_no", challan_no),
                                          ("material_code", material_code), ("invoice_qty", invoice_qty),
                                          ("vendor_quote_rates", vendor_quote_rates)) if v is None]
                if missing:
                    raise EngineError("MATERIAL invoice needs " + ", ".join(missing))
                result = _match_material(conn, project_id, vendor_id, po_number, challan_no, material_code,
                                         invoice_qty, vendor_quote_rates, invoice_amount)
            else:
                if asset_id is None or invoice_qty is None or vendor_quote_rates is None:
                    raise EngineError("RENTAL invoice needs asset_id, invoice_qty, vendor_quote_rates")
                result = _match_rental(conn, project_id, asset_id, invoice_qty, vendor_quote_rates, invoice_amount)
        invoice = VendorInvoice(
            project_id=project_id, vendor_id=vendor_id, vendor_invoice_no=vendor_invoice_no,
            invoice_category=invoice_category, po_number=po_number, challan_no=challan_no, asset_id=asset_id,
            subcontractor_id=subcontractor_id, material_code=material_code, invoice_date=invoice_date,
            invoice_qty=invoice_qty, invoice_amount=invoice_amount, gst_amount=gst_amount,
            vendor_quote_rates=vendor_quote_rates, gst_180_day_itc_due_date=gst_180_day_itc_due_date(invoice_date),
            three_way_match_status=result.three_way_match_status if result else None,
            match_detail=None if result is None else {
                "qty_delta": str(result.qty_delta), "rate_delta": str(result.rate_delta),
                "amount_delta": str(result.amount_delta), "reasons": list(result.reasons)},
            recorded_by_user_id=recorder_user_id)
        with acting_as(conn, recorder_user_id):
            insert_model(conn, invoice)
    return invoice


def approve_vendor_invoice(conn, approver_user_id: UUID, vendor_invoice_id: UUID,
                           resolution_note: Optional[str] = None) -> dict:
    """Billing Engineer / Admin / Director, within approval_limit_inr. A QTY_MISMATCH / RATE_MISMATCH invoice
    stays PENDING (MismatchUnresolvedError) until a resolution_note is supplied."""
    with conn.transaction():
        invoice = fetch_one(conn, "SELECT * FROM public.vendor_invoices WHERE vendor_invoice_id = %s FOR UPDATE",
                            (vendor_invoice_id,))
        if invoice is None:
            raise EngineError("vendor invoice not found")
        if invoice["invoice_approval_status"] != "PENDING":
            raise EngineError(f"invoice is already {invoice['invoice_approval_status']}")
        approver = fetch_one(conn, "SELECT role, approval_limit_inr, is_active FROM public.user_roles "
                                   "WHERE user_id = %s", (approver_user_id,))
        if approver is None or not approver["is_active"]:
            raise EngineError("approver not found")
        check_invoice_approval(invoice["three_way_match_status"], approver["role"], approver["approval_limit_inr"],
                               invoice["invoice_amount"] + invoice["gst_amount"], resolution_note)
        note = (resolution_note or "").strip() or None
        with acting_as(conn, approver_user_id):
            conn.execute("""UPDATE public.vendor_invoices SET invoice_approval_status = 'APPROVED',
                            approved_by_user_id = %s, approved_at = %s, resolution_note = %s
                            WHERE vendor_invoice_id = %s""",
                         (approver_user_id, datetime.now(timezone.utc), note, vendor_invoice_id))
    return fetch_one(conn, "SELECT * FROM public.vendor_invoices WHERE vendor_invoice_id = %s", (vendor_invoice_id,))


def reject_vendor_invoice(conn, approver_user_id: UUID, vendor_invoice_id: UUID,
                          resolution_note: Optional[str] = None) -> dict:
    """Billing Engineer / Admin / Director rejects a PENDING invoice (no rupee cap: rejecting pays nothing)."""
    with conn.transaction():
        invoice = fetch_one(conn, "SELECT * FROM public.vendor_invoices WHERE vendor_invoice_id = %s FOR UPDATE",
                            (vendor_invoice_id,))
        if invoice is None:
            raise EngineError("vendor invoice not found")
        if invoice["invoice_approval_status"] != "PENDING":
            raise EngineError(f"invoice is already {invoice['invoice_approval_status']}")
        approver = fetch_one(conn, "SELECT role, is_active FROM public.user_roles WHERE user_id = %s",
                             (approver_user_id,))
        if approver is None or not approver["is_active"] or approver["role"] not in APPROVER_ROLES:
            raise ApprovalNotAuthorizedError("only a Billing Engineer, Admin or Director can reject an invoice")
        with acting_as(conn, approver_user_id):
            conn.execute("UPDATE public.vendor_invoices SET invoice_approval_status = 'REJECTED', "
                         "resolution_note = %s WHERE vendor_invoice_id = %s",
                         ((resolution_note or "").strip() or None, vendor_invoice_id))
    return fetch_one(conn, "SELECT * FROM public.vendor_invoices WHERE vendor_invoice_id = %s", (vendor_invoice_id,))
