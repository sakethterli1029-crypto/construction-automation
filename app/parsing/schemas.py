"""Structured output requested from Gemini.

Every numeric field is a STRING copied exactly as written (CLAUDE.md "Zero LLM
Arithmetic"): Python converts it to Decimal and does all unit conversion and
math. No computed field exists in these schemas.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Intent = Literal["WORK_DONE", "MATERIAL_ISSUE", "MATERIAL_INWARD", "UNKNOWN"]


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


class ParsedMessage(BaseModel):
    intent: Intent = "UNKNOWN"
    work_done: Optional[ParsedWorkDone] = None
    material_issue: Optional[ParsedMaterialIssue] = None
    challan: Optional[ParsedChallan] = None
