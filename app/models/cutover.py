"""Ongoing-site cutover baselines: four immutable Day-0 anchor tables."""
from datetime import date

from pydantic import model_validator

from app.models.common import Code, Money, Qty, TableModel


class CutoverProjectBaseline(TableModel):
    TABLE = "cutover_project_baseline"
    project_id: Code
    cutover_date: date
    opening_billed_amount: Money
    opening_actual_cost_spent: Money
    opening_locked_retention: Money
    opening_client_advance_balance: Money

    @model_validator(mode="after")
    def _retention_within_billed(self):
        if self.opening_locked_retention > self.opening_billed_amount:
            raise ValueError("opening_locked_retention exceeds opening_billed_amount")
        return self


class CutoverSectionBoqBaseline(TableModel):
    TABLE = "cutover_section_boq_baseline"
    project_id: Code
    section_id: Code
    boq_item_code: Code
    opening_executed_qty: Qty


class CutoverMaterialBaseline(TableModel):
    TABLE = "cutover_material_baseline"
    project_id: Code
    material_code: Code
    opening_stock_qty: Qty


class CutoverSubcontractorBaseline(TableModel):
    TABLE = "cutover_subcontractor_baseline"
    project_id: Code
    subcontractor_id: Code
    opening_subcontractor_advance: Money
