"""Direct engineering imports: Bar Bending Schedule and Survey / Earthwork cross-sections."""
from pydantic import Field

from app.models.common import BarDiameterMm, Code, Dim, PositiveQty, Qty, SurveyLevel, TableModel


class BarBendingSchedule(TableModel):
    TABLE = "bar_bending_schedules"
    project_id: Code
    bbs_id: Code
    section_id: Code
    boq_item_code: Code
    bar_diameter_mm: BarDiameterMm
    cutting_length_m: Dim
    bar_count: int = Field(gt=0)
    theoretical_steel_weight_kg: PositiveQty


class SurveyCrossSection(TableModel):
    TABLE = "survey_cross_sections"
    project_id: Code
    chainage_or_section: str = Field(min_length=1, max_length=60)
    initial_ground_level: SurveyLevel
    design_level: SurveyLevel
    cut_volume_cum: Qty
    fill_volume_cum: Qty
