"""Stream #5 Site Indents & Requisitions: PENDING staging and locked indent ledger.

qty_needed_base_unit is normalized into the material's base_material_unit via
unit_conversion_factor; draft_rfq_id / draft_po_id are generated at approval.
"""
from datetime import date, datetime
from typing import Optional
from uuid import UUID, uuid4

from pydantic import Field

from app.models.common import (
    Code, EntryConfirmationStatus, Factor, PositiveQty, TableModel, UnitStr, UrgencyLevel,
)


class SiteIndentStaging(TableModel):
    TABLE = "site_indent_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    material_code: Code
    qty_needed: PositiveQty
    unit: UnitStr
    required_by_date: date
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    wbs_code: Optional[Code] = None
    urgency_level: UrgencyLevel = UrgencyLevel.NORMAL
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING


class SiteIndent(TableModel):
    TABLE = "site_indents"
    indent_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    material_code: Code
    qty_needed: PositiveQty
    unit: UnitStr
    unit_conversion_factor: Factor
    qty_needed_base_unit: PositiveQty
    required_by_date: date
    section_id: Code
    wbs_code: Optional[Code] = None
    urgency_level: UrgencyLevel
    draft_rfq_id: Optional[Code] = None
    draft_po_id: Optional[Code] = None
    timestamp: datetime
