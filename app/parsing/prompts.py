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


def build_prompt(boq_items: list, materials: list, text: Optional[str]) -> str:
    """boq_items: (code, description, unit); materials: (code, name, base_unit)."""
    g = load_glossary()
    reference = {k: g[k] for k in ("materials", "work_terms", "units", "hinglish_aliases")}
    parts = [
        INSTRUCTIONS,
        "Glossary:\n" + json.dumps(reference, ensure_ascii=False),
        "BOQ items (code | description | unit):\n" + "\n".join(" | ".join(r) for r in boq_items),
        "Materials (code | name | base unit):\n" + "\n".join(" | ".join(r) for r in materials),
        "Message text:\n" + (text if text else "(no text; read the attached photo)"),
    ]
    return "\n\n".join(parts)
