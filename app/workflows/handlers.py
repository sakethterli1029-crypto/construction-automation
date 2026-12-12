"""Per-gate domain adapters: the amount an approval is checked against, the existing approval primitive that
applies an APPROVE, what a REJECT does, and the evidence shown to the approver.

Nothing here does arithmetic of its own: amounts come from app.engine.approvals, and every approval is carried out
by the primitive that already owns that business rule (promotion.approve_work_done, purchase_orders, invoices,
variation_orders, qaqc_lock.close_ncr, ra_bills.director_approve_ra_bill). Each runs inside the caller's
transaction, so an APPROVE either fully applies or leaves nothing behind.
"""
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import Callable, Dict, List, Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one
from app.engine.approvals import emb_batch_value, variation_value
from app.engine.errors import EngineError
from app.services import invoices, promotion, purchase_orders, qaqc_lock, ra_bills, variation_orders

GATE_LABELS = {
    "EMB_BATCH": "Daily eMB batch", "PURCHASE_ORDER": "Purchase order", "VENDOR_INVOICE": "Vendor invoice",
    "VARIATION_ORDER": "Variation order rate", "NCR_CLOSURE": "NCR closure", "RA_BILL": "RA bill (client submission)",
}
MISMATCH = ("QTY_MISMATCH", "RATE_MISMATCH")


def _uuid(value: str, what: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise EngineError(f"{what} is not a valid id: {value!r}")


# ---------------------------------------------------------------------------
# eMB batch
# ---------------------------------------------------------------------------
def _batch_rows(conn, project_id: str, payload: dict, open_only: bool = True) -> list:
    ids = [_uuid(i, "staging_id") for i in payload.get("staging_ids", [])]
    if not ids:
        raise EngineError("an eMB batch needs at least one staging entry")
    rows = fetch_all(conn, """
        SELECT s.* FROM public.work_done_staging s
        WHERE s.project_id = %s AND s.staging_id = ANY(%s)
          AND (NOT %s OR (s.entry_confirmation_status = 'CONFIRMED'
               AND NOT EXISTS (SELECT 1 FROM public.emb_entries e WHERE e.staging_id = s.staging_id)))
        ORDER BY s.timestamp, s.staging_id""", (project_id, ids, open_only))
    return rows


def _emb_amount(conn, project_id, subject_ref, payload) -> Decimal:
    rows = _batch_rows(conn, project_id, payload)
    if not rows:
        raise EngineError("none of the batch entries is still waiting for approval")
    rates = {r["boq_item_code"]: r["unit_rate"] for r in fetch_all(
        conn, "SELECT boq_item_code, unit_rate FROM public.master_boq WHERE project_id = %s", (project_id,))}
    return emb_batch_value([SimpleNamespace(**r) for r in rows], rates)


def _emb_approve(conn, approver, req, note, overrides) -> dict:
    rows = _batch_rows(conn, req["project_id"], req["payload"])      # entries already promoted elsewhere are skipped
    for r in rows:
        promotion.approve_work_done(conn, approver, r["staging_id"])
    return {"promoted_entries": len(rows)}


def _emb_reject(conn, approver, req, note) -> dict:
    rows = _batch_rows(conn, req["project_id"], req["payload"])
    with acting_as(conn, approver):
        conn.execute("UPDATE public.work_done_staging SET entry_confirmation_status = 'REJECTED' "
                     "WHERE staging_id = ANY(%s) AND entry_confirmation_status = 'CONFIRMED'",
                     ([r["staging_id"] for r in rows],))
    return {"rejected_entries": len(rows)}


def _emb_describe(conn, req) -> dict:
    rows = _batch_rows(conn, req["project_id"], req["payload"], open_only=False)
    return {"lines": [f"{r['boq_item_code']} {r['entry_type']} {r['section_name']} ({r['entry_confirmation_status']})"
                      for r in rows[:20]],
            "photos": [{"label": f"{r['boq_item_code']} {r['section_name']}", "storage_path": r["live_photo_proof"]}
                       for r in rows if r["live_photo_proof"]][:12],
            "entries": len(rows)}


# ---------------------------------------------------------------------------
# Purchase order
# ---------------------------------------------------------------------------
def _po_amount(conn, project_id, subject_ref, payload) -> Decimal:
    purchase_orders._po_row(conn, project_id, subject_ref)       # must exist
    total = purchase_orders.po_total(conn, project_id, subject_ref)
    if total <= 0:
        raise EngineError("a purchase order without lines cannot be sent for approval")
    return total


def _po_describe(conn, req) -> dict:
    po = purchase_orders._po_row(conn, req["project_id"], req["subject_ref"])
    lines = purchase_orders.po_lines(conn, req["project_id"], req["subject_ref"])
    return {"vendor_id": po["vendor_id"], "po_date": str(po["po_date"]),
            "po_approval_status": po["po_approval_status"], "source_indent_id": str(po["source_indent_id"] or ""),
            "lines": [f"{ln['material_code']}: {ln['po_qty']} x {ln['po_unit_rate']}" for ln in lines], "photos": []}


# ---------------------------------------------------------------------------
# Vendor invoice
# ---------------------------------------------------------------------------
def _invoice(conn, project_id: str, subject_ref: str) -> dict:
    row = fetch_one(conn, "SELECT * FROM public.vendor_invoices WHERE vendor_invoice_id = %s AND project_id = %s",
                    (_uuid(subject_ref, "vendor_invoice_id"), project_id))
    if row is None:
        raise EngineError("vendor invoice not found on this project")
    return row


def _invoice_amount(conn, project_id, subject_ref, payload) -> Decimal:
    inv = _invoice(conn, project_id, subject_ref)
    return inv["invoice_amount"] + inv["gst_amount"]


def _invoice_note_required(conn, req) -> bool:
    return _invoice(conn, req["project_id"], req["subject_ref"])["three_way_match_status"] in MISMATCH


def _invoice_describe(conn, req) -> dict:
    inv = _invoice(conn, req["project_id"], req["subject_ref"])
    photos = []
    if inv["invoice_category"] == "MATERIAL" and inv["challan_no"]:
        photos = [{"label": f"Challan {inv['challan_no']}", "storage_path": r["challan_photo"]} for r in fetch_all(
            conn, """SELECT challan_photo FROM public.material_receipts WHERE project_id = %s AND vendor_id = %s
                     AND challan_no = %s AND challan_photo IS NOT NULL""",
            (inv["project_id"], inv["vendor_id"], inv["challan_no"]))]
    return {"vendor_invoice_no": inv["vendor_invoice_no"], "invoice_category": inv["invoice_category"],
            "three_way_match_status": inv["three_way_match_status"], "match_detail": inv["match_detail"],
            "gst_180_day_itc_due_date": str(inv["gst_180_day_itc_due_date"]),
            "invoice_amount": str(inv["invoice_amount"]), "gst_amount": str(inv["gst_amount"]), "photos": photos,
            "requires_resolution_note": inv["three_way_match_status"] in MISMATCH}


# ---------------------------------------------------------------------------
# Variation order signed rate
# ---------------------------------------------------------------------------
def _vo_rate(payload: dict) -> Decimal:
    try:
        return Decimal(str(payload["proposed_rate"]))
    except (KeyError, ArithmeticError):
        raise EngineError("a variation order request needs a proposed_rate")


def _vo_amount(conn, project_id, subject_ref, payload) -> Decimal:
    vo = variation_orders.get_variation_order(conn, project_id, _uuid(subject_ref, "variation_order_id"))
    if vo["variation_order_signed_rate"] is not None:
        raise EngineError("this variation order is already signed")
    return variation_value(vo["executed_qty"], _vo_rate(payload))


def _vo_approve(conn, approver, req, note, overrides) -> dict:
    rate = Decimal(str((overrides or {}).get("signed_rate") or _vo_rate(req["payload"])))
    vo = variation_orders.sign_variation_order(conn, approver, req["project_id"],
                                               _uuid(req["subject_ref"], "variation_order_id"), rate)
    return {"variation_order_signed_rate": str(vo["variation_order_signed_rate"])}


def _vo_describe(conn, req) -> dict:
    vo = variation_orders.get_variation_order(conn, req["project_id"], _uuid(req["subject_ref"], "variation_order_id"))
    hind = fetch_one(conn, "SELECT photo_proof, weather_log FROM public.hindrance_log WHERE project_id = %s "
                           "AND hindrance_id = %s", (req["project_id"], vo["hindrance_id"]))
    return {"description": vo["unbilled_extra_item_description"], "executed_qty": str(vo["executed_qty"]),
            "unit": vo["unit"], "supporting_instruction_ref": vo["supporting_instruction_ref"],
            "proposed_rate": req["payload"].get("proposed_rate"),
            "photos": [{"label": "Hindrance photo", "storage_path": hind["photo_proof"]}]
            if hind and hind["photo_proof"] else []}


# ---------------------------------------------------------------------------
# NCR closure
# ---------------------------------------------------------------------------
def _ncr(conn, project_id: str, ncr_id: str) -> dict:
    row = fetch_one(conn, "SELECT * FROM public.qa_qc_checks WHERE project_id = %s AND ncr_id = %s",
                    (project_id, ncr_id))
    if row is None:
        raise EngineError(f"NCR {ncr_id} not found on this project")
    return row


def _ncr_amount(conn, project_id, subject_ref, payload) -> Optional[Decimal]:
    if _ncr(conn, project_id, subject_ref)["ncr_closure_signoff"]:
        raise EngineError("this NCR is already closed")
    return None


def _ncr_describe(conn, req) -> dict:
    c = _ncr(conn, req["project_id"], req["subject_ref"])
    return {"ncr_id": c["ncr_id"], "pour_batch_id": str(c["pour_batch_id"]),
            "compressive_strength_mpa": str(c["compressive_strength_mpa"]),
            "target_characteristic_strength_mpa": str(c["target_characteristic_strength_mpa"]),
            "cube_test_age_days": c["cube_test_age_days"], "corrective_action": req["payload"].get("corrective_action"),
            "photos": [{"label": "Lab slip", "storage_path": c["lab_slip_photo"]}] if c["lab_slip_photo"] else []}


# ---------------------------------------------------------------------------
# RA bill
# ---------------------------------------------------------------------------
def _bill(conn, project_id: str, ra_bill_no: str) -> dict:
    row = fetch_one(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s AND ra_bill_no = %s",
                    (project_id, ra_bill_no))
    if row is None:
        raise EngineError(f"RA bill {ra_bill_no} not found")
    return row


def _bill_amount(conn, project_id, subject_ref, payload) -> Decimal:
    bill = _bill(conn, project_id, subject_ref)
    if bill["ra_bill_approval_status"] != "DRAFT":
        raise EngineError(f"RA bill is already {bill['ra_bill_approval_status']}")
    return abs(bill["net_receivable_amount"])      # a recovery bill can be negative; authority looks at the size


def _bill_describe(conn, req) -> dict:
    b = _bill(conn, req["project_id"], req["subject_ref"])
    keys = ("client_category", "current_bill_gross_amount", "cumulative_billed_amount", "retention_deduction",
            "advance_adjustment", "it_tds_deduction", "gst_tds_deduction", "bocw_cess_deduction", "gst_payable",
            "net_receivable_amount")
    return {**{k: str(b[k]) for k in keys}, "as_of": str(b["as_of"]), "photos": []}


@dataclass(frozen=True)
class GateHandler:
    amount: Callable          # (conn, project_id, subject_ref, payload) -> Optional[Decimal]
    approve: Callable         # (conn, approver_id, request_row, note, overrides) -> dict
    reject: Callable          # (conn, approver_id, request_row, note) -> dict
    describe: Callable        # (conn, request_row) -> dict
    requires_note: Callable = lambda conn, req: False


def _nothing(conn, approver, req, note) -> dict:
    return {}


HANDLERS: Dict[str, GateHandler] = {
    "EMB_BATCH": GateHandler(_emb_amount, _emb_approve, _emb_reject, _emb_describe),
    "PURCHASE_ORDER": GateHandler(
        _po_amount,
        lambda c, a, r, n, o: {"po_approval_status": purchase_orders.approve_purchase_order(
            c, a, r["project_id"], r["subject_ref"])["po_approval_status"]},
        lambda c, a, r, n: {"po_approval_status": purchase_orders.reject_purchase_order(
            c, a, r["project_id"], r["subject_ref"])["po_approval_status"]},
        _po_describe),
    "VENDOR_INVOICE": GateHandler(
        _invoice_amount,
        lambda c, a, r, n, o: {"invoice_approval_status": invoices.approve_vendor_invoice(
            c, a, _uuid(r["subject_ref"], "vendor_invoice_id"), n)["invoice_approval_status"]},
        lambda c, a, r, n: {"invoice_approval_status": invoices.reject_vendor_invoice(
            c, a, _uuid(r["subject_ref"], "vendor_invoice_id"), n)["invoice_approval_status"]},
        _invoice_describe, _invoice_note_required),
    "VARIATION_ORDER": GateHandler(_vo_amount, _vo_approve, _nothing, _vo_describe),
    "NCR_CLOSURE": GateHandler(
        _ncr_amount,
        lambda c, a, r, n, o: {"emb_rows_released": qaqc_lock.close_ncr(c, a, r["project_id"], r["subject_ref"])},
        _nothing, _ncr_describe),
    "RA_BILL": GateHandler(
        _bill_amount,
        lambda c, a, r, n, o: (ra_bills.director_approve_ra_bill(c, a, r["project_id"], r["subject_ref"])
                               or {"ra_bill_approval_status": "DIRECTOR_APPROVED"}),
        _nothing, _bill_describe),
}
