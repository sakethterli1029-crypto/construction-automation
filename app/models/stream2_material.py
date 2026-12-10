"""Stream #2 Material Inward & Consumption: staging rows and locked ledger rows.

weighbridge_net_weight is always in KG. Ledger rows carry the
unit_conversion_factor applied and the normalized base-unit quantity.
"""
from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    Code, EntryConfirmationStatus, Factor, Money, PositiveQty, TableModel, UnitStr,
)


def _check_inward_qty(m):
    if m.qty_received is None and m.weighbridge_net_weight is None:
        raise ValueError("qty_received or weighbridge_net_weight is required")
    if m.qty_received is not None and m.unit is None:
        raise ValueError("qty_received needs a unit")
    return m


class MaterialInwardStaging(TableModel):
    TABLE = "material_inward_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    challan_no: str = Field(min_length=1, max_length=60)
    vendor_id: Code
    po_number: Optional[Code] = None
    material_code: Code
    qty_received: Optional[PositiveQty] = None
    unit: Optional[UnitStr] = None
    weighbridge_net_weight: Optional[PositiveQty] = None
    fuel_rate_per_liter: Optional[Money] = None
    delivery_timestamp: datetime
    challan_photo: Optional[str] = None
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING

    @model_validator(mode="after")
    def _qty(self):
        return _check_inward_qty(self)


class MaterialReceipt(TableModel):
    TABLE = "material_receipts"
    receipt_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    challan_no: str = Field(min_length=1, max_length=60)
    vendor_id: Code
    po_number: Optional[Code] = None
    material_code: Code
    qty_received: Optional[PositiveQty] = None
    unit: Optional[UnitStr] = None
    weighbridge_net_weight: Optional[PositiveQty] = None
    fuel_rate_per_liter: Optional[Money] = None
    delivery_timestamp: datetime
    challan_photo: Optional[str] = None
    unit_conversion_factor: Factor
    received_qty_base_unit: PositiveQty

    @model_validator(mode="after")
    def _qty(self):
        return _check_inward_qty(self)


class MaterialIssueStaging(TableModel):
    TABLE = "material_issue_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    material_code: Code
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    wbs_code: Optional[Code] = None
    qty_issued_or_consumed: PositiveQty
    unit: UnitStr
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING


class MaterialIssue(TableModel):
    TABLE = "material_issues"
    issue_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    material_code: Code
    section_id: Code
    wbs_code: Optional[Code] = None
    qty_issued_or_consumed: PositiveQty
    unit: UnitStr
    unit_conversion_factor: Factor
    issued_qty_base_unit: PositiveQty
    timestamp: datetime
