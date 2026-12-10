"""Stream #1 Work Done & Measurements: PENDING staging row and locked eMB row."""
from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    BillingHoldStatus, Code, Dim, EmbApprovalStatus, EntryConfirmationStatus, EntryType,
    GpsCoords, Qty, TableModel, UnitStr,
)


def _has_measurement(m) -> bool:
    return any(v is not None for v in (m.count_or_raw_qty, m.length_m, m.breadth_m, m.depth_or_height_m))


class WorkDoneStaging(TableModel):
    TABLE = "work_done_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    wbs_code: Optional[Code] = None
    boq_item_code: Optional[Code] = None
    entry_type: EntryType = EntryType.ADD
    subcontractor_id: Optional[Code] = None
    pour_batch_id: Optional[UUID] = None
    length_m: Optional[Dim] = None
    breadth_m: Optional[Dim] = None
    depth_or_height_m: Optional[Dim] = None
    count_or_raw_qty: Optional[Qty] = None
    unit: Optional[UnitStr] = None
    live_photo_proof: Optional[str] = None
    gps_coords: Optional[GpsCoords] = None
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING

    @model_validator(mode="after")
    def _measurement_present(self):
        if not _has_measurement(self):
            raise ValueError("at least one of count_or_raw_qty / length_m / breadth_m / depth_or_height_m")
        return self


class EmbEntry(TableModel):
    TABLE = "emb_entries"
    emb_entry_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    section_id: Code
    wbs_code: Optional[Code] = None
    boq_item_code: Code
    entry_type: EntryType
    subcontractor_id: Optional[Code] = None
    pour_batch_id: Optional[UUID] = None
    length_m: Optional[Dim] = None
    breadth_m: Optional[Dim] = None
    depth_or_height_m: Optional[Dim] = None
    count_or_raw_qty: Optional[Qty] = None
    unit: UnitStr
    computed_qty: Qty
    cumulative_qty: Qty
    photo_and_gps_audit_link: Optional[str] = None
    timestamp: datetime
    billing_hold_status: BillingHoldStatus = BillingHoldStatus.READY
    billing_engineer_emb_approval: EmbApprovalStatus = EmbApprovalStatus.PENDING
    approved_by_user_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _consistent(self):
        if not _has_measurement(self):
            raise ValueError("at least one of count_or_raw_qty / length_m / breadth_m / depth_or_height_m")
        if self.billing_engineer_emb_approval == EmbApprovalStatus.APPROVED.value and (
            self.approved_by_user_id is None or self.approved_at is None
        ):
            raise ValueError("APPROVED eMB rows need approved_by_user_id and approved_at")
        return self
