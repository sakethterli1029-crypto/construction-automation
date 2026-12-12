"""Stream #3 Labour & Subcontractor Attendance: wage card, PENDING staging, locked register.

morning_muster_headcount (typed by the supervisor), wbs_allocated_headcount and the
optional gate_biometric_headcount are three separate numbers by design.
"""
from datetime import date, datetime
from typing import Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    Code, EmploymentType, EntryConfirmationStatus, Headcount, PositiveMoney, ShiftHours, TableModel,
)


class TradeWageRate(TableModel):
    TABLE = "trade_wage_rates"
    project_id: Code
    trade: Code
    standard_daily_wage_rate: PositiveMoney


def _sub_matches_type(m):
    is_sub = m.employment_type == EmploymentType.SUBCONTRACTOR.value
    if is_sub != (m.subcontractor_id is not None):
        raise ValueError("subcontractor_id is required for SUBCONTRACTOR attendance and forbidden otherwise")
    return m


class AttendanceStaging(TableModel):
    TABLE = "attendance_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    attendance_date: date
    employment_type: EmploymentType
    subcontractor_id: Optional[Code] = None
    trade: Code
    morning_muster_headcount: Headcount
    gate_biometric_headcount: Optional[Headcount] = None
    wbs_allocated_headcount: Headcount
    headcount_photo_proof: Optional[str] = None
    shift_hours: ShiftHours
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    wbs_code: Optional[Code] = None
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING

    @model_validator(mode="after")
    def _sub(self):
        return _sub_matches_type(self)


class AttendanceRegister(TableModel):
    TABLE = "attendance_register"
    attendance_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    attendance_date: date
    employment_type: EmploymentType
    subcontractor_id: Optional[Code] = None
    trade: Code
    morning_muster_headcount: Headcount
    gate_biometric_headcount: Optional[Headcount] = None
    wbs_allocated_headcount: Headcount
    headcount_photo_proof: Optional[str] = None
    shift_hours: ShiftHours
    section_id: Code
    wbs_code: Optional[Code] = None
    timestamp: datetime

    @model_validator(mode="after")
    def _sub(self):
        return _sub_matches_type(self)
