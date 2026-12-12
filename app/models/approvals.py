"""Slice 4B: the approval inbox (one row per LangGraph thread) and the idempotent decision log."""
from datetime import datetime
from typing import Any, Dict, Literal, Optional
from uuid import UUID

from pydantic import Field

from app.models.common import Code, Money, TableModel

GateType = Literal["EMB_BATCH", "PURCHASE_ORDER", "VENDOR_INVOICE", "VARIATION_ORDER", "NCR_CLOSURE", "RA_BILL"]
RequestStatus = Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"]
Decision = Literal["APPROVE", "REJECT"]
ResultStatus = Literal["PROCESSING", "APPLIED", "FAILED"]


class ApprovalRequest(TableModel):
    TABLE = "approval_requests"
    JSONB_FIELDS = ("payload",)
    approval_request_id: UUID
    project_id: Code
    gate_type: GateType
    subject_ref: str = Field(min_length=1, max_length=120)
    subject_amount_inr: Optional[Money] = None
    director_only: bool = False
    escalated_to_director: bool = False
    thread_id: str = Field(min_length=1, max_length=80)
    status: RequestStatus = "PENDING"
    payload: Dict[str, Any] = Field(default_factory=dict)
    requested_by_user_id: UUID
    decided_by_user_id: Optional[UUID] = None
    decided_at: Optional[datetime] = None
    decision_note: Optional[str] = None
    last_error: Optional[str] = None
    notified_at: Optional[datetime] = None


class ApprovalDecision(TableModel):
    TABLE = "approval_decisions"
    JSONB_FIELDS = ("result_body",)
    decision_id: UUID
    approval_request_id: UUID
    project_id: Code
    idempotency_key: str = Field(min_length=1, max_length=128)
    decided_by_user_id: UUID
    decision: Decision
    note: Optional[str] = None
    request_hash: str = Field(min_length=64, max_length=64)
    result_status: ResultStatus = "PROCESSING"
    result_body: Optional[Dict[str, Any]] = None
