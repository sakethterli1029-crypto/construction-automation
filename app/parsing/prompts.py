"""Prompt for the Gemini parser: extraction only, never arithmetic."""
import json
from functools import lru_cache
from typing import Optional

from app.config import PROJECT_ROOT

INSTRUCTIONS = """You extract data from messages sent by construction site staff in India (English / Hinglish).
Return JSON matching the schema. You are a transcriber, NOT a calculator.

Rules:
- NEVER add, multiply, convert units, total or estimate anything. Copy every number exactly as written,
  keeping a unit suffix if one is attached (e.g. "150mm", "8.45 MT").
- If a value is not stated, return null. Do not invent or default values.
- section_name: copy the location words exactly as typed. Do not translate them to an official name.
- intent WORK_DONE: measured work (dimensions or quantity of a BOQ item in a section).
- intent MATERIAL_ISSUE: material issued or consumed at a section.
- intent MATERIAL_INWARD: material delivered at the gate, including a Delivery Challan or weighbridge slip photo.
- intent ATTENDANCE: morning headcount of a trade crew (in-house daily wage or a subcontractor's gang).
  Copy the headcounts exactly as typed. NEVER count people in a photo.
- intent MACHINERY_LOG: an excavator / JCB / tipper / roller log: start and end hour-meter or odometer
  reading, idle and breakdown hours, diesel issued. A photo of the meter may be read; copy the digits
  shown and give field_confidences. asset_id only from the machinery list below.
- intent SITE_INDENT: a request for material to be supplied ("need 200 bags cement by kal").
  Copy required_by_date exactly as typed; do not convert it.
- intent HINDRANCE: a delay or extra work: rain, drawing delay, client extra work, material shortage.
  Copy start_time / end_time as typed ("10am", "2:30 pm"). hindrance_or_variation_type and
  responsibility_party are classifications only (CLIENT, WEATHER, CONTRACTOR or VENDOR). Never compute hours.
  Variation fields (variation_executed_qty, unit, supporting_instruction_ref) only for client_extra.
- intent QA_QC: concrete / ITP quality records: slump, cube test strength in MPa and its age in days,
  checklist responses. Copy numbers exactly as typed; never convert or judge pass/fail.
- intent UNKNOWN: anything else.
- boq_item_code / material_code: pick only from the lists below; null if unsure.
- entry_type is DEDUCT only for openings / deductions ("deduct", "less", "minus", "kaato").
- Never estimate measurements or quantities from a photo of site work. Measurements come only from typed text.
- For a challan photo, give field_confidences (0 to 1) for every field you extract; use a low score for
  smudged, handwritten or partly hidden values.
"""


@lru_cache(maxsize=1)
def load_glossary() -> dict:
    return json.loads((PROJECT_ROOT / "fixtures" / "glossary.json").read_text(encoding="utf-8"))


def build_prompt(boq_items: list, materials: list, text: Optional[str], assets: Optional[list] = None,
                 trades: Optional[list] = None) -> str:
    """boq_items: (code, description, unit); materials: (code, name, base_unit);
    assets: (asset_id, asset_name, asset_type); trades: trade names from the wage cards."""
    g = load_glossary()
    reference = {k: g[k] for k in ("materials", "work_terms", "units", "hinglish_aliases")}
    parts = [
        INSTRUCTIONS,
        "Glossary:\n" + json.dumps(reference, ensure_ascii=False),
        "BOQ items (code | description | unit):\n" + "\n".join(" | ".join(r) for r in boq_items),
        "Materials (code | name | base unit):\n" + "\n".join(" | ".join(r) for r in materials),
        "Machinery (asset_id | name | type):\n" + "\n".join(" | ".join(r) for r in (assets or [])),
        "Trades: " + ", ".join(trades or []),
        "Message text:\n" + (text if text else "(no text; read the attached photo)"),
    ]
    return "\n\n".join(parts)
