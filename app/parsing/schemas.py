"""Structured output requested from Gemini.

Every numeric field is a STRING copied exactly as written (CLAUDE.md "Zero LLM
Arithmetic"): Python converts it to Decimal and does all unit conversion and
math. No computed field exists in these schemas.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Intent = Literal["WORK_DONE", "MATERIAL_ISSUE", "MATERIAL_INWARD", "ATTENDANCE", "MACHINERY_LOG",
                 "SITE_INDENT", "HINDRANCE", "QA_QC", "UNKNOWN"]


class ParsedWorkDone(BaseModel):
    section_name: Optional[str] = None
    boq_item_code: Optional[str] = None
    entry_type: Literal["ADD", "DEDUCT"] = "ADD"
    subcontractor_id: Optional[str] = None
    length_m: Optional[str] = None
    breadth_m: Optional[str] = None
    depth_or_height_m: Optional[str] = None
    count_or_raw_qty: Optional[str] = None


class ParsedMaterialIssue(BaseModel):
    section_name: Optional[str] = None
    material_code: Optional[str] = None
    material_text: Optional[str] = None
    qty_issued_or_consumed: Optional[str] = None
    unit: Optional[str] = None


class FieldConfidence(BaseModel):
    field: str
    confidence: float  # 0..1, a model score, never used in any calculation


class ParsedChallan(BaseModel):
    challan_no: Optional[str] = None
    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    po_number: Optional[str] = None
    material_code: Optional[str] = None
    material_text: Optional[str] = None
    qty_received: Optional[str] = None
    unit: Optional[str] = None
    weighbridge_net_weight: Optional[str] = None
    fuel_rate_per_liter: Optional[str] = None
    field_confidences: List[FieldConfidence] = Field(default_factory=list)


class ParsedAttendance(BaseModel):
    """Headcounts are typed by the supervisor; a photo is only proof, never counted by the model."""
    attendance_date: Optional[str] = None            # as typed ("today", "10/12", ...)
    employment_type: Optional[Literal["IN_HOUSE_DAILY_WAGE", "SUBCONTRACTOR"]] = None
    subcontractor_id: Optional[str] = None
    trade: Optional[str] = None
    morning_muster_headcount: Optional[str] = None
    gate_biometric_headcount: Optional[str] = None
    wbs_allocated_headcount: Optional[str] = None
    shift_hours: Optional[str] = None
    section_name: Optional[str] = None
    wbs_code: Optional[str] = None


class ParsedMachineryLog(BaseModel):
    log_date: Optional[str] = None
    asset_id: Optional[str] = None
    asset_name: Optional[str] = None
    section_name: Optional[str] = None
    start_meter_reading: Optional[str] = None
    end_meter_reading: Optional[str] = None
    idle_hours: Optional[str] = None
    breakdown_hours: Optional[str] = None
    diesel_issued_liters: Optional[str] = None
    field_confidences: List[FieldConfidence] = Field(default_factory=list)


class ParsedIndent(BaseModel):
    material_code: Optional[str] = None
    material_text: Optional[str] = None
    qty_needed: Optional[str] = None
    unit: Optional[str] = None
    required_by_date: Optional[str] = None           # as typed ("kal", "15 dec", ...)
    section_name: Optional[str] = None
    wbs_code: Optional[str] = None
    urgency_level: Optional[Literal["NORMAL", "URGENT", "CRITICAL"]] = None


class ParsedHindrance(BaseModel):
    section_name: Optional[str] = None
    wbs_code: Optional[str] = None
    hindrance_or_variation_type: Optional[Literal["rain", "drawing_delay", "client_extra", "material_shortage"]] = None
    responsibility_party: Optional[Literal["CLIENT", "WEATHER", "CONTRACTOR", "VENDOR"]] = None
    start_time: Optional[str] = None                 # clock time as typed ("10am")
    end_time: Optional[str] = None
    variation_executed_qty: Optional[str] = None
    unit: Optional[str] = None
    supporting_instruction_ref: Optional[str] = None
    description_text: Optional[str] = None
    weather_log: Optional[str] = None


class ParsedChecklistItem(BaseModel):
    item: str
    response: str                                    # copied as typed: OK / NOT OK / PASS / FAIL / NA ...


class ParsedQaQc(BaseModel):
    section_name: Optional[str] = None
    boq_item_code: Optional[str] = None
    slump_mm: Optional[str] = None
    cube_test_age_days: Optional[str] = None
    compressive_strength_mpa: Optional[str] = None
    checklist: List[ParsedChecklistItem] = Field(default_factory=list)
    field_confidences: List[FieldConfidence] = Field(default_factory=list)   # display only, never used in a calculation


class ParsedMessage(BaseModel):
    intent: Intent = "UNKNOWN"
    work_done: Optional[ParsedWorkDone] = None
    material_issue: Optional[ParsedMaterialIssue] = None
    challan: Optional[ParsedChallan] = None
    attendance: Optional[ParsedAttendance] = None
    machinery_log: Optional[ParsedMachineryLog] = None
    indent: Optional[ParsedIndent] = None
    hindrance: Optional[ParsedHindrance] = None
    qa_qc: Optional[ParsedQaQc] = None
