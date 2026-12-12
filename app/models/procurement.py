"""Materials (norms, conversions, ABC/EOQ/ROL params), vendors & POs, subcontractors."""
from datetime import date, datetime
from typing import Optional
from uuid import UUID

from pydantic import Field, model_validator

from app.models.common import (
    BaseMaterialUnit, Code, CriticalityPriorityFlag, Days, Factor, FromUnit, Gstin, Money,
    NormQty, Pct, PoApprovalStatus, PositiveQty, Qty, TableModel,
)


class Material(TableModel):
    TABLE = "materials"
    project_id: Code
    material_code: Code
    material_name: str = Field(min_length=1, max_length=120)
    base_material_unit: BaseMaterialUnit
    total_project_estimated_qty: Qty
    unit_purchase_price: Money
    criticality_priority_flag: CriticalityPriorityFlag
    ordering_cost_per_po: Money
    holding_cost_per_unit_period: Optional[Money] = None
    carrying_cost_pct: Optional[Pct] = None
    min_order_qty_moq: Qty
    site_storage_capacity_limit: Optional[PositiveQty] = None
    avg_lead_time_days: Days
    max_lead_time_days: Days
    planned_avg_daily_consumption: Qty
    max_daily_consumption: Qty
    safety_stock_days: Days

    @model_validator(mode="after")
    def _consistent(self):
        if self.holding_cost_per_unit_period is None and self.carrying_cost_pct is None:
            raise ValueError("one of holding_cost_per_unit_period / carrying_cost_pct is required")
        if self.max_lead_time_days < self.avg_lead_time_days:
            raise ValueError("max_lead_time_days < avg_lead_time_days")
        if self.max_daily_consumption < self.planned_avg_daily_consumption:
            raise ValueError("max_daily_consumption < planned_avg_daily_consumption")
        return self


class MaterialUnitConversion(TableModel):
    TABLE = "material_unit_conversions"
    project_id: Code
    material_code: Code
    from_unit: FromUnit
    unit_conversion_factor: Factor


class MaterialConsumptionNorm(TableModel):
    TABLE = "material_consumption_norms"
    project_id: Code
    boq_item_code: Code
    material_code: Code
    theoretical_qty_per_unit_work: NormQty
    allowable_wastage_pct: Pct
    rate_analysis_recipe_id: Optional[UUID] = None


class Vendor(TableModel):
    TABLE = "vendors"
    vendor_id: Code
    entity_or_division_id: Code
    vendor_name: str = Field(min_length=1, max_length=200)
    gstin: Gstin
    credit_days: int = Field(ge=0)


class PurchaseOrder(TableModel):
    TABLE = "purchase_orders"
    project_id: Code
    po_number: Code
    po_date: date
    vendor_id: Code
    po_approval_status: PoApprovalStatus = PoApprovalStatus.PENDING_APPROVAL
    approved_by_user_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None
    created_by_user_id: Optional[UUID] = None
    source_indent_id: Optional[UUID] = None

    @model_validator(mode="after")
    def _approval_complete(self):
        if self.po_approval_status == PoApprovalStatus.APPROVED.value and (
                self.approved_by_user_id is None or self.approved_at is None):
            raise ValueError("an APPROVED purchase order needs approved_by_user_id and approved_at")
        return self


class PurchaseOrderLine(TableModel):
    TABLE = "purchase_order_lines"
    project_id: Code
    po_number: Code
    material_code: Code
    po_qty: PositiveQty
    po_unit_rate: Money


class Subcontractor(TableModel):
    TABLE = "subcontractors"
    subcontractor_id: Code
    entity_or_division_id: Code
    subcontractor_name: str = Field(min_length=1, max_length=200)


class ProjectSubcontractor(TableModel):
    TABLE = "project_subcontractors"
    project_id: Code
    subcontractor_id: Code
    advance_recovery_pct: Pct


class SubcontractorWorkRate(TableModel):
    TABLE = "subcontractor_work_rates"
    project_id: Code
    subcontractor_id: Code
    boq_item_code: Code
    piece_rate: Money
