"""Purchase orders: create (optionally pre-filled from an approved site indent), approve, reject.

A PO is created PENDING_APPROVAL and only counts as stock on order once APPROVED. Approval authority is
checked here (app.engine.approvals) and again by the database trigger on purchase_orders. draft_po_prefill
only drafts: any value the person types always wins over the pre-filled one.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Iterable, Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.approvals import authorize_decision, po_total_amount
from app.engine.errors import EngineError
from app.models.procurement import PurchaseOrder, PurchaseOrderLine
from app.services.actors import OFFICE_ROLES, load_actor
from app.services.promotion import draft_po_prefill


@dataclass(frozen=True)
class PoLineInput:
    material_code: Optional[str] = None
    po_qty: Optional[Decimal] = None
    po_unit_rate: Optional[Decimal] = None


def _po_row(conn, project_id: str, po_number: str, for_update: bool = False) -> dict:
    row = fetch_one(conn, "SELECT * FROM public.purchase_orders WHERE project_id = %s AND po_number = %s"
                    + (" FOR UPDATE" if for_update else ""), (project_id, po_number))
    if row is None:
        raise EngineError(f"purchase order {po_number} not found")
    return row


def po_lines(conn, project_id: str, po_number: str) -> list:
    return fetch_all(conn, """SELECT material_code, po_qty, po_unit_rate FROM public.purchase_order_lines
                              WHERE project_id = %s AND po_number = %s ORDER BY material_code""",
                     (project_id, po_number))


def po_total(conn, project_id: str, po_number: str) -> Decimal:
    return po_total_amount(SimpleNamespace(**r) for r in po_lines(conn, project_id, po_number))


def create_purchase_order(conn, creator_user_id: UUID, project_id: str, po_date: date, po_number: Optional[str] = None,
                          vendor_id: Optional[str] = None, lines: Iterable[PoLineInput] = (),
                          source_indent_id: Optional[UUID] = None) -> dict:
    actor = load_actor(conn, creator_user_id)
    actor.require_role(OFFICE_ROLES, "creating a purchase order")
    actor.require_member(project_id)
    lines = list(lines)

    prefill = None
    if source_indent_id is not None:
        indent = fetch_one(conn, "SELECT * FROM public.site_indents WHERE indent_id = %s AND project_id = %s",
                           (source_indent_id, project_id))
        if indent is None:
            raise EngineError("site indent not found on this project")
        existing = fetch_one(conn, "SELECT po_number FROM public.purchase_orders WHERE source_indent_id = %s "
                                   "AND po_approval_status <> 'REJECTED'", (source_indent_id,))
        if existing:
            raise EngineError(f"this indent already has purchase order {existing['po_number']}")
        prefill = draft_po_prefill(conn, SimpleNamespace(**indent), po_date)
        po_number = po_number or prefill["draft_po_id"]
        vendor_id = vendor_id or prefill["suggested_vendor_id"]
        if not lines:
            lines = [PoLineInput(material_code=prefill["material_code"])]
        lines = [PoLineInput(
            ln.material_code or prefill["material_code"],
            ln.po_qty if ln.po_qty is not None else max(prefill["qty_needed_base_unit"],
                                                        prefill["recommended_order_qty"] or Decimal(0)),
            ln.po_unit_rate if ln.po_unit_rate is not None else prefill["last_po_unit_rate"]) for ln in lines]

    if not po_number:
        raise EngineError("po_number is required")
    if not vendor_id:
        raise EngineError("vendor_id is required (no previous PO to suggest one)")
    if not lines:
        raise EngineError("a purchase order needs at least one line")
    if len({ln.material_code for ln in lines}) != len(lines):
        raise EngineError("a material may appear only once per purchase order")
    models = []
    for ln in lines:
        if ln.po_unit_rate is None or ln.po_qty is None or ln.material_code is None:
            raise EngineError("every line needs material_code, po_qty and po_unit_rate")
        models.append(PurchaseOrderLine(project_id=project_id, po_number=po_number, material_code=ln.material_code,
                                        po_qty=ln.po_qty, po_unit_rate=ln.po_unit_rate))
    header = PurchaseOrder(project_id=project_id, po_number=po_number, po_date=po_date, vendor_id=vendor_id,
                           created_by_user_id=creator_user_id, source_indent_id=source_indent_id)
    with conn.transaction():
        with acting_as(conn, creator_user_id):
            insert_model(conn, header)
            for m in models:
                insert_model(conn, m)
    return {"po_number": po_number, "vendor_id": vendor_id, "po_approval_status": "PENDING_APPROVAL",
            "total_amount": po_total_amount(models), "prefill": prefill}


def approve_purchase_order(conn, approver_user_id: UUID, project_id: str, po_number: str) -> dict:
    with conn.transaction():
        po = _po_row(conn, project_id, po_number, for_update=True)
        if po["po_approval_status"] != "PENDING_APPROVAL":
            raise EngineError(f"purchase order is already {po['po_approval_status']}")
        actor = load_actor(conn, approver_user_id)
        actor.require_member(project_id)
        total = po_total(conn, project_id, po_number)
        authorize_decision("PURCHASE_ORDER", actor.role, actor.approval_limit_inr, total)
        with acting_as(conn, approver_user_id):
            conn.execute("""UPDATE public.purchase_orders SET po_approval_status = 'APPROVED',
                            approved_by_user_id = %s, approved_at = %s WHERE project_id = %s AND po_number = %s""",
                         (approver_user_id, datetime.now(timezone.utc), project_id, po_number))
    return _po_row(conn, project_id, po_number)


def reject_purchase_order(conn, approver_user_id: UUID, project_id: str, po_number: str) -> dict:
    with conn.transaction():
        po = _po_row(conn, project_id, po_number, for_update=True)
        if po["po_approval_status"] != "PENDING_APPROVAL":
            raise EngineError(f"purchase order is already {po['po_approval_status']}")
        actor = load_actor(conn, approver_user_id)
        actor.require_member(project_id)
        actor.require_role(OFFICE_ROLES, "rejecting a purchase order")
        with acting_as(conn, approver_user_id):
            conn.execute("UPDATE public.purchase_orders SET po_approval_status = 'REJECTED' "
                         "WHERE project_id = %s AND po_number = %s", (project_id, po_number))
    return _po_row(conn, project_id, po_number)
