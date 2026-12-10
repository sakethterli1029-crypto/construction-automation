"""Core master rows: entity limits, projects, users, BOQ, sections, WBS."""
from datetime import date
from typing import Optional
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from app.models.common import (
    ALLOWED_GST_SLABS, FIELD_ROLES, AppRole, ClientCategory, Code, DependencyType, GstSlab,
    Money, Pct, PhoneE164, PositiveMoney, PositiveQty, TableModel, UnitStr,
)


class EntityCreditLimit(TableModel):
    TABLE = "entity_credit_limits"
    entity_or_division_id: Code
    sanctioned_bg_limit: Money
    sanctioned_cc_od_limit: Money
    active_tender_bid_value: Money


class RateAnalysisRecipe(TableModel):
    """Stub FK target for the future Rate Analysis -> Priced BOQ module."""
    TABLE = "rate_analysis_recipes"
    rate_analysis_recipe_id: UUID
    entity_or_division_id: Code


class Project(TableModel):
    TABLE = "projects"
    project_id: Code
    entity_or_division_id: Code
    project_name: str = Field(min_length=1, max_length=200)
    client_name: str = Field(min_length=1, max_length=200)
    client_category: ClientCategory
    contract_value: PositiveMoney
    start_date: date
    planned_duration_days: int = Field(gt=0)
    budget_at_completion: PositiveMoney
    client_payment_credit_days: int = Field(ge=0)
    client_advance_recovery_pct: Pct
    defect_liability_period_months: int = Field(ge=0)
    tds_pct: Pct
    gst_tds_pct: Pct
    bocw_cess_pct: Pct


class UserRole(TableModel):
    TABLE = "user_roles"
    user_id: UUID
    entity_or_division_id: Code
    full_name: str = Field(min_length=1, max_length=120)
    role: AppRole
    approval_limit_inr: Money
    whatsapp_phone_e164: PhoneE164
    is_active: bool = True

    @model_validator(mode="after")
    def _field_roles_have_no_limit(self):
        if AppRole(self.role) in FIELD_ROLES and self.approval_limit_inr != 0:
            raise ValueError("field roles cannot carry an approval_limit_inr")
        return self


class UserProjectAssignment(TableModel):
    TABLE = "user_project_assignments"
    user_id: UUID
    project_id: Code


class MasterBoqItem(TableModel):
    TABLE = "master_boq"
    project_id: Code
    boq_item_code: Code
    item_description: str = Field(min_length=1)
    unit: UnitStr
    contracted_qty: PositiveQty
    unit_rate: Money
    gst_slab: GstSlab
    retention_pct: Pct
    rate_analysis_recipe_id: Optional[UUID] = None

    @field_validator("gst_slab")
    @classmethod
    def _valid_slab(cls, v):
        if v not in ALLOWED_GST_SLABS:
            raise ValueError(f"gst_slab must be one of {sorted(ALLOWED_GST_SLABS)}")
        return v


class CustomSection(TableModel):
    TABLE = "custom_sections"
    project_id: Code
    section_id: Code
    section_name: str = Field(min_length=1, max_length=80)
    parent_section_id: Optional[Code] = None

    @model_validator(mode="after")
    def _not_own_parent(self):
        if self.parent_section_id == self.section_id:
            raise ValueError("a section cannot be its own parent")
        return self


class SectionBoqAllocation(TableModel):
    TABLE = "section_boq_allocations"
    project_id: Code
    section_id: Code
    boq_item_code: Code
    section_allocated_qty_ceiling: PositiveQty


class WbsActivity(TableModel):
    TABLE = "wbs_activities"
    project_id: Code
    wbs_code: Code
    activity_name: str = Field(min_length=1, max_length=200)
    section_id: Code
    boq_item_code: Optional[Code] = None
    planned_start_date: date
    planned_end_date: date
    planned_value_curve: Money

    @model_validator(mode="after")
    def _dates_ordered(self):
        if self.planned_end_date < self.planned_start_date:
            raise ValueError("planned_end_date precedes planned_start_date")
        return self


class WbsDependency(TableModel):
    TABLE = "wbs_dependencies"
    project_id: Code
    wbs_code: Code
    predecessor_wbs_code: Code
    dependency_type: DependencyType
    lag_days: int = 0

    @model_validator(mode="after")
    def _no_self_loop(self):
        if self.wbs_code == self.predecessor_wbs_code:
            raise ValueError("an activity cannot depend on itself")
        return self
