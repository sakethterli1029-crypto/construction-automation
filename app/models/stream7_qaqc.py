"""Stream #7 QA/QC + ITP Quality Baselines + the Phase 2 pour & cube-test lock tables.

pass_fail_status is decided by app.engine.qaqc (never by the LLM). A FAIL always
carries an ncr_id; ncr_closure_signoff is Director-only (RLS update policy, CHECK
and a SECURITY DEFINER trigger).
"""
from datetime import date, datetime
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    Code, EntryConfirmationStatus, Mpa, PassFailStatus, ReminderStatus, SlumpMm, TableModel,
)


class ItpQualityBaseline(TableModel):
    TABLE = "itp_quality_baselines"
    project_id: Code
    boq_item_code: Code
    mandatory_checklist_id: Code
    cube_test_required_flag: bool = False
    test_intervals_days: List[int] = Field(default_factory=lambda: [7, 28], min_length=1)
    target_characteristic_strength_mpa: Optional[Mpa] = None

    @model_validator(mode="after")
    def _cube(self):
        if any(d <= 0 for d in self.test_intervals_days) or self.test_intervals_days != sorted(set(self.test_intervals_days)):
            raise ValueError("test_intervals_days must be strictly increasing positive integers")
        if self.cube_test_required_flag and self.target_characteristic_strength_mpa is None:
            raise ValueError("cube_test_required_flag needs target_characteristic_strength_mpa")
        return self


class PourBatch(TableModel):
    TABLE = "pour_batches"
    pour_batch_id: UUID
    project_id: Code
    staging_id: UUID
    section_id: Code
    boq_item_code: Code
    pour_date: date
    submitted_by_user_id: UUID


class CubeTestReminder(TableModel):
    TABLE = "cube_test_reminders"
    reminder_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    pour_batch_id: UUID
    test_age_days: int = Field(gt=0)
    due_date: date
    reminder_status: ReminderStatus = ReminderStatus.SCHEDULED
    sent_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _sent(self):
        if self.reminder_status != ReminderStatus.SCHEDULED.value and self.sent_at is None:
            raise ValueError("a SENT / RESULT_RECORDED reminder needs sent_at")
        return self


class QaQcStaging(TableModel):
    TABLE = "qa_qc_staging"
    JSONB_FIELDS = ("itp_checklist_responses",)
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    boq_item_code: Optional[Code] = None
    pour_batch_id: Optional[UUID] = None
    itp_checklist_responses: Optional[Dict[str, Any]] = None
    slump_mm: Optional[SlumpMm] = None
    cube_test_age_days: Optional[int] = Field(default=None, gt=0)
    compressive_strength_mpa: Optional[Mpa] = None
    lab_slip_photo: Optional[str] = None
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING

    @model_validator(mode="after")
    def _content(self):
        if self.compressive_strength_mpa is not None and self.cube_test_age_days is None:
            raise ValueError("compressive_strength_mpa needs cube_test_age_days")
        if self.slump_mm is None and self.compressive_strength_mpa is None and self.itp_checklist_responses is None:
            raise ValueError("a QA/QC entry needs slump_mm, a cube result or checklist responses")
        return self


class QaQcCheck(TableModel):
    TABLE = "qa_qc_checks"
    JSONB_FIELDS = ("itp_checklist_responses",)
    qa_qc_check_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    section_id: Code
    boq_item_code: Code
    pour_batch_id: Optional[UUID] = None
    itp_checklist_responses: Optional[Dict[str, Any]] = None
    slump_mm: Optional[SlumpMm] = None
    cube_test_age_days: Optional[int] = Field(default=None, gt=0)
    compressive_strength_mpa: Optional[Mpa] = None
    target_characteristic_strength_mpa: Optional[Mpa] = None
    lab_slip_photo: Optional[str] = None
    early_age_low_flag: bool = False
    pass_fail_status: PassFailStatus
    ncr_id: Optional[Code] = None
    ncr_closure_signoff: bool = False
    ncr_closed_by_user_id: Optional[UUID] = None
    ncr_closed_at: Optional[datetime] = None
    timestamp: datetime

    @model_validator(mode="after")
    def _ncr(self):
        failed = self.pass_fail_status == PassFailStatus.FAIL.value
        if failed != (self.ncr_id is not None):
            raise ValueError("a FAIL needs an ncr_id and a PASS cannot have one")
        if failed and self.pour_batch_id is None:
            raise ValueError("a FAIL must be linked to a pour_batch_id")
        if self.ncr_closure_signoff and (
            self.ncr_closed_by_user_id is None or self.ncr_closed_at is None or self.ncr_id is None
        ):
            raise ValueError("ncr_closure_signoff needs ncr_id, ncr_closed_by_user_id and ncr_closed_at")
        return self
