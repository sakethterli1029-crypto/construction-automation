"""Stream #6 Hindrances & Scope Variations: staging, locked hindrance log and the VO register.

downtime_hours is computed in Python from start_time / end_time (never by the LLM).
Variation fields are only legal on `client_extra` entries. variation_order_signed_rate
is Director-only (RLS update policy + CHECK).
"""
from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    Code, EntryConfirmationStatus, GpsCoords, Hours, HindranceType, Money, PositiveQty, ResponsibilityParty,
    TableModel, UnitStr,
)


def _consistent(m):
    if m.end_time < m.start_time:
        raise ValueError("end_time must be >= start_time")
    has_variation = any(v is not None for v in (m.variation_executed_qty, m.unit, m.supporting_instruction_ref))
    if has_variation and m.hindrance_or_variation_type != HindranceType.client_extra.value:
        raise ValueError("variation fields are only allowed for client_extra entries")
    if m.variation_executed_qty is not None and m.unit is None:
        raise ValueError("variation_executed_qty needs a unit")
    return m


class HindranceStaging(TableModel):
    TABLE = "hindrance_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    wbs_code: Optional[Code] = None
    hindrance_or_variation_type: HindranceType
    responsibility_party: ResponsibilityParty
    start_time: datetime
    end_time: datetime
    downtime_hours: Hours
    variation_executed_qty: Optional[PositiveQty] = None
    unit: Optional[UnitStr] = None
    supporting_instruction_ref: Optional[str] = Field(default=None, max_length=120)
    description_text: str = Field(min_length=1)
    photo_proof: Optional[str] = None
    gps_coords: Optional[GpsCoords] = None
    weather_log: Optional[str] = None
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING

    @model_validator(mode="after")
    def _ok(self):
        return _consistent(self)


class HindranceLog(TableModel):
    TABLE = "hindrance_log"
    hindrance_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    section_id: Code
    wbs_code: Optional[Code] = None
    hindrance_or_variation_type: HindranceType
    responsibility_party: ResponsibilityParty
    start_time: datetime
    end_time: datetime
    downtime_hours: Hours
    variation_executed_qty: Optional[PositiveQty] = None
    unit: Optional[UnitStr] = None
    supporting_instruction_ref: Optional[str] = Field(default=None, max_length=120)
    description_text: str = Field(min_length=1)
    photo_proof: Optional[str] = None
    gps_coords: Optional[GpsCoords] = None
    weather_log: Optional[str] = None
    timestamp: datetime

    @model_validator(mode="after")
    def _ok(self):
        return _consistent(self)


class VariationOrder(TableModel):
    TABLE = "variation_orders"
    variation_order_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    hindrance_id: UUID
    section_id: Code
    unbilled_extra_item_description: str = Field(min_length=1)
    executed_qty: PositiveQty
    unit: UnitStr
    supporting_instruction_ref: Optional[str] = Field(default=None, max_length=120)
    variation_order_signed_rate: Optional[Money] = None
    signed_by_user_id: Optional[UUID] = None
    signed_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _signed_complete(self):
        if self.variation_order_signed_rate is not None and (self.signed_by_user_id is None or self.signed_at is None):
            raise ValueError("a signed VO rate needs signed_by_user_id and signed_at")
        return self
