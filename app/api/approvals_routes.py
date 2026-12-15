"""Approval inbox, decisions (resume of a paused LangGraph gate) and single-step staging approvals."""
import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import ApiContext, db, get_context, json_body, office_actor, project_actor
from app.api.serialize import ok
from app.db import fetch_one
from app.services import promotion, staging_inbox
from app.services.actors import Actor
from app.workflows.gates import Forbidden, NotFound

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

# one-step approvals (no multi-day gate): the eMB ledger (WD) goes through the EMB_BATCH gate instead
STREAM_APPROVERS = {
    "IN": promotion.approve_material_inward, "MI": promotion.approve_material_issue,
    "AT": promotion.approve_attendance, "PM": promotion.approve_machinery_log,
    "SI": promotion.approve_site_indent, "HV": promotion.approve_hindrance, "QC": promotion.approve_qa_qc,
}


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(APPROVE|REJECT)$")
    note: Optional[str] = Field(default=None, max_length=1000)
    overrides: Optional[dict] = None


@router.get("/approvals")
def approvals(project_id: Optional[str] = None, status: str = Query("PENDING", pattern="^(PENDING|APPROVED|REJECTED)$"),
              actor: Actor = Depends(office_actor), ctx: ApiContext = Depends(get_context), conn=Depends(db)):
    return ok(ctx.gates.list_inbox(conn, actor, project_id, status))


@router.get("/approvals/{request_id}")
def approval_detail(request_id: UUID, actor: Actor = Depends(office_actor), ctx: ApiContext = Depends(get_context),
                    conn=Depends(db)):
    detail = ctx.gates.get_request(conn, actor, request_id)
    ttl = min(ctx.settings.signed_url_ttl_seconds, 300)
    photos = []
    for p in detail["evidence"].pop("photos", []):
        try:
            url = ctx.storage.signed_url(p["storage_path"], ttl)       # short-lived; never stored
        except Exception:
            log.warning("could not sign evidence photo for %s", request_id)
            url = None
        photos.append({"label": p["label"], "signed_url": url, "expires_in_seconds": ttl})
    detail["evidence"]["photos"] = photos
    return ok(detail)


@router.post("/approvals/{request_id}/decision")
def decide(request_id: UUID, body: dict = Depends(json_body), idempotency_key: Optional[str] = Header(default=None),
           actor: Actor = Depends(office_actor), ctx: ApiContext = Depends(get_context)):
    if not idempotency_key:
        raise HTTPException(422, "the Idempotency-Key header is required")
    d = DecisionBody.model_validate(body)
    result = ctx.gates.decide(request_id, actor, d.decision, d.note, d.overrides, idempotency_key)
    return ok(result)


@router.get("/projects/{project_id}/staging-approvals")
def staging_approvals(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    """CONFIRMED material issue / inward entries awaiting a one-click approval (Billing Engineer, Admin or Director)."""
    return ok(staging_inbox.list_staging_approvals(conn, project_id))


@router.post("/projects/{project_id}/staging/{stream}/{staging_id}/approve")
def approve_staging(project_id: str, stream: str, staging_id: UUID, actor: Actor = Depends(project_actor),
                    ctx: ApiContext = Depends(get_context), conn=Depends(db)):
    from app.services.common import STAGING_TABLES
    if stream == "WD":
        raise HTTPException(422, "eMB work-done entries are approved in a daily batch (POST /emb-batches)")
    if stream not in STREAM_APPROVERS:
        raise HTTPException(404, f"unknown stream {stream!r}")
    row = fetch_one(conn, f"SELECT project_id FROM public.{STAGING_TABLES[stream]} WHERE staging_id = %s", (staging_id,))
    if row is None or row["project_id"] != project_id:
        raise NotFound("entry not found on this project")
    entry = STREAM_APPROVERS[stream](conn, actor.user_id, staging_id)
    out = {"stream": stream, "staging_id": staging_id, "approved": True}
    if stream == "SI":
        from datetime import datetime
        from app.engine.decimal_utils import IST
        out["draft_po_prefill"] = promotion.draft_po_prefill(conn, entry, datetime.now(IST).date())
    if stream == "QC" and entry.pass_fail_status == "FAIL" and entry.ncr_id:
        rid = ctx.gates.request_gate("NCR_CLOSURE", project_id, entry.ncr_id, actor.user_id,
                                     {"corrective_action": None})
        out["ncr_id"], out["ncr_approval_request_id"] = entry.ncr_id, rid
    return ok(out)
