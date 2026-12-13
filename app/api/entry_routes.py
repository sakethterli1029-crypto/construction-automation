"""Office data entry: strict Pydantic/Decimal forms. Validation happens before any write, and every write runs
as the signed-in user, so RLS and the database triggers enforce the role rules a second time.
Field roles (Site Engineer, Storekeeper, Operator, Supervisor) never reach this module: they get 403 first."""
import secrets
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple, Type, Union, get_args, get_origin
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import ApiContext, db, get_context, json_body, master_actor, office_actor, project_actor
from app.api.serialize import ok
from app.db import acting_as, fetch_one, insert_model
from app.engine.decimal_utils import IST
from app.engine.errors import EngineError
from app.models.common import Code, Money, PositiveQty, TableModel
from app.models.commercial import BankInstrument, SitePettyCashExpense, SubcontractorAdvance, TreasuryTransaction
from app.models.cutover import (
    CutoverMaterialBaseline, CutoverProjectBaseline, CutoverSectionBoqBaseline, CutoverSubcontractorBaseline,
)
from app.models.masters import Project
from app.models.procurement import Subcontractor, Vendor
from app.models.stream4_machinery import MachineryAsset
from app.services.actors import MASTER_EDITOR_ROLES, OFFICE_ROLES, Actor
from app.services.invoices import record_vendor_invoice
from app.services.purchase_orders import PoLineInput, create_purchase_order
from app.services.ra_bills import draft_ra_bill
from app.services.settlement import compute_and_store_settlement
from app.workflows.gates import GateError

router = APIRouter(prefix="/api")


# ---------------------------------------------------------------------------
# Generic record forms (one registry entry per table)
# ---------------------------------------------------------------------------
class Kind:
    def __init__(self, model: Type[TableModel], label: str, roles: Tuple[str, ...], scope: str):
        self.model, self.label, self.roles, self.scope = model, label, roles, scope     # scope: project|entity|root


KINDS: Dict[str, Kind] = {
    "cutover_project": Kind(CutoverProjectBaseline, "Cutover - project baseline (once)", MASTER_EDITOR_ROLES, "project"),
    "cutover_section_boq": Kind(CutoverSectionBoqBaseline, "Cutover - opening qty per section + BOQ item",
                                MASTER_EDITOR_ROLES, "project"),
    "cutover_material": Kind(CutoverMaterialBaseline, "Cutover - opening stock per material", MASTER_EDITOR_ROLES, "project"),
    "cutover_subcontractor": Kind(CutoverSubcontractorBaseline, "Cutover - opening subcontractor advance",
                                  MASTER_EDITOR_ROLES, "project"),
    "treasury_transaction": Kind(TreasuryTransaction, "Treasury - receipt / payment / CC-OD / advance / retention",
                                 OFFICE_ROLES, "project"),
    "subcontractor_advance": Kind(SubcontractorAdvance, "Subcontractor advance paid", OFFICE_ROLES, "project"),
    "petty_cash": Kind(SitePettyCashExpense, "Site petty cash expense", OFFICE_ROLES, "project"),
    "vendor": Kind(Vendor, "Vendor", MASTER_EDITOR_ROLES, "entity"),
    "subcontractor": Kind(Subcontractor, "Subcontractor", MASTER_EDITOR_ROLES, "entity"),
    "machinery_asset": Kind(MachineryAsset, "Machinery asset", MASTER_EDITOR_ROLES, "entity"),
    "bank_instrument": Kind(BankInstrument, "Bank guarantee / EMD / FSD", MASTER_EDITOR_ROLES, "entity"),
    "project": Kind(Project, "Project (contract master)", ("DIRECTOR",), "root"),
}
TABLE_NAMES = {"project": "projects"}


def _field_type(annotation) -> Tuple[str, Optional[list]]:
    origin = get_origin(annotation)
    if origin is Union:
        inner = [a for a in get_args(annotation) if a is not type(None)]
        return _field_type(inner[0]) if inner else ("text", None)
    if isinstance(annotation, type):
        if issubclass(annotation, bool):
            return "boolean", None
        if issubclass(annotation, int) and not issubclass(annotation, bool):
            return "integer", None
        if issubclass(annotation, Decimal):
            return "decimal", None
        if issubclass(annotation, datetime):
            return "datetime", None
        if issubclass(annotation, date):
            return "date", None
        if issubclass(annotation, UUID):
            return "uuid", None
        if hasattr(annotation, "__members__"):
            return "choice", [m.value for m in annotation]
    return "text", None


def form_spec(kind: str) -> dict:
    k = KINDS[kind]
    hidden = {"project_id", "entity_or_division_id"} - ({"entity_or_division_id"} if k.scope == "root" else set())
    if k.scope == "root":
        hidden = {"entity_or_division_id"}
    fields = []
    for name, f in k.model.model_fields.items():
        if name in hidden:
            continue
        typ, options = _field_type(f.annotation)
        fields.append({"name": name, "type": typ, "options": options, "required": f.is_required()})
    return {"kind": kind, "label": k.label, "roles": list(k.roles), "scope": k.scope, "fields": fields}


@router.get("/forms")
def forms(actor: Actor = Depends(office_actor)):
    return ok([form_spec(n) for n, k in KINDS.items() if actor.role in k.roles])


def _insert_record(conn, actor: Actor, kind: str, body: dict, project_id: Optional[str]) -> dict:
    k = KINDS[kind]
    actor.require_role(k.roles, f"entering {k.label}")
    data = {key: (None if value == "" else value) for key, value in body.items()}
    if k.scope == "project":
        actor.require_member(project_id)
        data["project_id"] = project_id
    else:
        data["entity_or_division_id"] = actor.entity_or_division_id
    model = k.model.model_validate(data)
    with conn.transaction(), acting_as(conn, actor.user_id):
        insert_model(conn, model)
    return model.model_dump(mode="python")


@router.post("/projects/{project_id}/records/{kind}", status_code=201)
def create_project_record(project_id: str, kind: str, body: dict = Depends(json_body),
                          actor: Actor = Depends(project_actor), conn=Depends(db)):
    if kind not in KINDS or KINDS[kind].scope != "project":
        raise HTTPException(404, f"unknown project form {kind!r}")
    return ok(_insert_record(conn, actor, kind, body, project_id), 201)


@router.post("/records/{kind}", status_code=201)
def create_entity_record(kind: str, body: dict = Depends(json_body), actor: Actor = Depends(office_actor), conn=Depends(db)):
    if kind not in KINDS or KINDS[kind].scope == "project":
        raise HTTPException(404, f"unknown form {kind!r}")
    return ok(_insert_record(conn, actor, kind, body, None), 201)


# ---------------------------------------------------------------------------
# Gate-opening forms
# ---------------------------------------------------------------------------
class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _open_gate(ctx: ApiContext, gate: str, project_id: str, subject: str, actor: Actor, payload: Optional[dict] = None):
    """The approval request is opened after the subject is committed; a failure here leaves the subject
    visible and reports why no approval request exists."""
    try:
        return str(ctx.gates.request_gate(gate, project_id, subject, actor.user_id, payload)), None
    except (GateError, EngineError) as exc:
        return None, str(exc)


class PoLineBody(_Body):
    material_code: Optional[Code] = None
    po_qty: Optional[PositiveQty] = None
    po_unit_rate: Optional[Money] = None


class PoBody(_Body):
    po_number: Optional[Code] = None
    po_date: date
    vendor_id: Optional[Code] = None
    lines: List[PoLineBody] = []
    source_indent_id: Optional[UUID] = None


@router.post("/projects/{project_id}/purchase-orders", status_code=201)
def new_purchase_order(project_id: str, body: dict = Depends(json_body), actor: Actor = Depends(project_actor),
                       ctx: ApiContext = Depends(get_context), conn=Depends(db)):
    b = PoBody.model_validate(body)
    po = create_purchase_order(conn, actor.user_id, project_id, b.po_date, b.po_number, b.vendor_id,
                               [PoLineInput(ln.material_code, ln.po_qty, ln.po_unit_rate) for ln in b.lines],
                               b.source_indent_id)
    rid, err = _open_gate(ctx, "PURCHASE_ORDER", project_id, po["po_number"], actor)
    return ok({**po, "approval_request_id": rid, "gate_error": err}, 201)


class InvoiceBody(_Body):
    vendor_id: Code
    vendor_invoice_no: str = Field(min_length=1, max_length=60)
    invoice_category: str = Field(pattern="^(MATERIAL|RENTAL|SUBCONTRACTOR|SERVICE)$")
    invoice_date: date
    invoice_amount: Money
    gst_amount: Money
    po_number: Optional[Code] = None
    challan_no: Optional[str] = Field(default=None, min_length=1, max_length=60)
    asset_id: Optional[Code] = None
    subcontractor_id: Optional[Code] = None
    material_code: Optional[Code] = None
    invoice_qty: Optional[PositiveQty] = None
    vendor_quote_rates: Optional[Money] = None


@router.post("/projects/{project_id}/vendor-invoices", status_code=201)
def new_vendor_invoice(project_id: str, body: dict = Depends(json_body), actor: Actor = Depends(project_actor),
                       ctx: ApiContext = Depends(get_context), conn=Depends(db)):
    b = InvoiceBody.model_validate({k: (None if v == "" else v) for k, v in body.items()})
    inv = record_vendor_invoice(conn, actor.user_id, project_id, **b.model_dump())
    rid, err = _open_gate(ctx, "VENDOR_INVOICE", project_id, str(inv.vendor_invoice_id), actor)
    return ok({"vendor_invoice_id": inv.vendor_invoice_id, "three_way_match_status": inv.three_way_match_status,
               "match_detail": inv.match_detail, "invoice_approval_status": inv.invoice_approval_status,
               "approval_request_id": rid, "gate_error": err}, 201)


class RaBillBody(_Body):
    as_of: date
    ra_bill_no: Optional[Code] = None


@router.post("/projects/{project_id}/ra-bills", status_code=201)
def new_ra_bill(project_id: str, body: dict = Depends(json_body), actor: Actor = Depends(project_actor),
                ctx: ApiContext = Depends(get_context), conn=Depends(db)):
    b = RaBillBody.model_validate(body)
    bill = draft_ra_bill(conn, actor.user_id, project_id, b.as_of, b.ra_bill_no)
    rid, err = _open_gate(ctx, "RA_BILL", project_id, bill.ra_bill_no, actor)
    return ok({"ra_bill_no": bill.ra_bill_no, "net_receivable_amount": bill.net_receivable_amount,
               "ra_bill_approval_status": bill.ra_bill_approval_status, "approval_request_id": rid,
               "gate_error": err}, 201)


class SubmitBody(_Body):
    ra_bill_submission_date: date


class CertLine(_Body):
    boq_item_code: Code
    client_certified_qty: Decimal = Field(ge=0, max_digits=15, decimal_places=3)


class CertifyBody(_Body):
    client_certification_date: date
    lines: List[CertLine] = []


def _bill_transition(conn, actor: Actor, project_id: str, ra_bill_no: str, from_status: str, to_status: str,
                     column: str, value: date, lines: List[CertLine] = ()):
    actor.require_role(("DIRECTOR",), "moving an RA bill to the client")        # ra_bills UPDATE is Director-only (RLS)
    with conn.transaction(), acting_as(conn, actor.user_id):
        n = conn.execute(f"UPDATE public.ra_bills SET ra_bill_approval_status = %s, {column} = %s "
                         "WHERE project_id = %s AND ra_bill_no = %s AND ra_bill_approval_status = %s",
                         (to_status, value, project_id, ra_bill_no, from_status)).rowcount
        if n != 1:
            raise EngineError(f"RA bill {ra_bill_no} is not {from_status} on this project")
        for ln in lines:
            m = conn.execute("UPDATE public.ra_bill_lines SET client_certified_qty = %s WHERE project_id = %s "
                             "AND ra_bill_no = %s AND boq_item_code = %s",
                             (ln.client_certified_qty, project_id, ra_bill_no, ln.boq_item_code)).rowcount
            if m != 1:
                raise EngineError(f"RA bill {ra_bill_no} has no line {ln.boq_item_code}")
    return {"ra_bill_no": ra_bill_no, "ra_bill_approval_status": to_status}


@router.post("/projects/{project_id}/ra-bills/{ra_bill_no}/submit")
def submit_ra_bill(project_id: str, ra_bill_no: str, body: dict = Depends(json_body),
                   actor: Actor = Depends(project_actor), conn=Depends(db)):
    b = SubmitBody.model_validate(body)
    return ok(_bill_transition(conn, actor, project_id, ra_bill_no, "DIRECTOR_APPROVED", "SUBMITTED",
                               "ra_bill_submission_date", b.ra_bill_submission_date))


@router.post("/projects/{project_id}/ra-bills/{ra_bill_no}/certify")
def certify_ra_bill(project_id: str, ra_bill_no: str, body: dict = Depends(json_body),
                    actor: Actor = Depends(project_actor), conn=Depends(db)):
    b = CertifyBody.model_validate(body)
    return ok(_bill_transition(conn, actor, project_id, ra_bill_no, "SUBMITTED", "CERTIFIED",
                               "client_certification_date", b.client_certification_date, b.lines))


class SettlementBody(_Body):
    subcontractor_id: Code
    period_start: date
    period_end: date


@router.post("/projects/{project_id}/settlements", status_code=201)
def new_settlement(project_id: str, body: dict = Depends(json_body), actor: Actor = Depends(project_actor),
                   conn=Depends(db)):
    b = SettlementBody.model_validate(body)
    s = compute_and_store_settlement(conn, actor.user_id, project_id, b.subcontractor_id, b.period_start, b.period_end)
    return ok(s, 201)


class EmbBatchBody(_Body):
    staging_ids: List[UUID] = Field(min_length=1, max_length=500)


@router.post("/projects/{project_id}/emb-batches", status_code=201)
def new_emb_batch(project_id: str, body: dict = Depends(json_body), actor: Actor = Depends(project_actor),
                  ctx: ApiContext = Depends(get_context)):
    b = EmbBatchBody.model_validate(body)
    today = datetime.now(IST).date()
    ref = f"EMB-{project_id}-{today:%Y%m%d}-M{secrets.token_hex(3)}"
    rid = ctx.gates.request_gate("EMB_BATCH", project_id, ref, actor.user_id,
                                 {"staging_ids": [str(i) for i in b.staging_ids], "batch_date": today.isoformat()})
    return ok({"approval_request_id": str(rid), "subject_ref": ref}, 201)


class VoRequestBody(_Body):
    proposed_rate: Money


@router.post("/projects/{project_id}/variation-orders/{variation_order_id}/sign-request", status_code=201)
def request_vo_signature(project_id: str, variation_order_id: UUID, body: dict = Depends(json_body),
                         actor: Actor = Depends(project_actor), ctx: ApiContext = Depends(get_context)):
    b = VoRequestBody.model_validate(body)
    rid = ctx.gates.request_gate("VARIATION_ORDER", project_id, str(variation_order_id), actor.user_id,
                                 {"proposed_rate": str(b.proposed_rate)})
    return ok({"approval_request_id": str(rid)}, 201)


class NcrRequestBody(_Body):
    corrective_action: str = Field(min_length=3, max_length=2000)


@router.post("/projects/{project_id}/ncrs/{ncr_id}/closure-request", status_code=201)
def request_ncr_closure(project_id: str, ncr_id: str, body: dict = Depends(json_body),
                        actor: Actor = Depends(project_actor), ctx: ApiContext = Depends(get_context)):
    b = NcrRequestBody.model_validate(body)
    rid = ctx.gates.request_gate("NCR_CLOSURE", project_id, ncr_id, actor.user_id,
                                 {"corrective_action": b.corrective_action})
    return ok({"approval_request_id": str(rid)}, 201)
