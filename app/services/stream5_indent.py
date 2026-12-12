"""Stream #5 Site Indents & Requisitions: parsed text -> PENDING -> CONFIRMED.

The requested quantity is normalized into the material's base_material_unit (unit_conversion_factor)
in Python; the card shows current_site_stock_qty and open_po_pending_qty so the sender sees whether
the material is already on the way. draft_rfq_id / draft_po_id are issued at office approval.
"""
from datetime import datetime
from typing import Optional
from uuid import UUID

from app.db import acting_as, insert_model
from app.engine.decimal_utils import site_date
from app.engine.inventory import normalize_movement
from app.matching.section_matcher import match_section
from app.models.stream5_indent import SiteIndentStaging
from app.parsing.guards import ParseRejected, check_provenance, parse_qty, parse_site_date, resolve_unit
from app.parsing.schemas import ParsedIndent
from app.services import cards, stream_flow
from app.services.common import (
    Outcome, Sender, UserError, load_own_staging, project_sections, resolve_wbs, section_aliases, section_name_of,
)
from app.services.stream2_material import _material, conversions, resolve_material
from app.services.stock_status import load_stock_status

TABLE = "site_indent_staging"
STREAM = "SI"


def build_card(conn, row: dict):
    pid, code = row["project_id"], row["material_code"]
    material = _material(conn, pid, code)
    _, base_qty = normalize_movement(conversions(conn, pid, code), row["qty_needed"], row["unit"])
    base = material["base_material_unit"]
    status = load_stock_status(conn, pid, code, site_date(row["timestamp"]))
    lines = [
        "*Indent: please check*",
        f"Material: {material['material_name']} ({code})",
        f"Needed: {row['qty_needed']} {row['unit']} = {base_qty} {base}",
        f"Required by: {row['required_by_date']:%d-%b-%Y}",
        f"Section: {section_name_of(conn, pid, row['section_id'])}",
        f"Urgency: {row['urgency_level']}",
        f"Stock on site: {status.current_site_stock_qty} {base}; already on order: {status.open_po_pending_qty} {base}",
    ]
    if status.open_po_pending_qty > 0:
        lines.append("ℹ Part of this is already on an open PO.")
    return cards.confirm_card(STREAM, row["staging_id"], lines)


def create_draft(conn, sender: Sender, project_id: str, parsed: ParsedIndent, source_text: str,
                 timestamp: datetime, staging_id: UUID) -> Outcome:
    material = resolve_material(conn, project_id, parsed.material_code, parsed.material_text)
    code = material["material_code"]
    if parsed.qty_needed is None:
        raise ParseRejected("How much is needed? e.g. 'cement 200 bori kal blk a slab'.")
    check_provenance({"qty_needed": parsed.qty_needed}, source_text,
                     [code, parsed.section_name or "", parsed.wbs_code or ""])
    qty, suffix = parse_qty(parsed.qty_needed)
    if qty <= 0:
        raise ParseRejected("Quantity must be more than zero.")
    available = conversions(conn, project_id, code)
    unit = resolve_unit(parsed.unit or suffix, set(available))

    ref_day = site_date(timestamp)
    needed_by = parse_site_date(parsed.required_by_date, ref_day, future=True)
    if needed_by is None:
        raise UserError("By when do you need it? e.g. 'kal', 'aaj', or '15 dec'.")
    if needed_by < ref_day:
        raise ParseRejected("The required-by date is in the past.")

    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    typed = (parsed.section_name or "(not stated)").strip()[:120]
    section = match.matched
    wbs = resolve_wbs(conn, project_id, parsed.wbs_code, section.section_id if section else None)
    model = SiteIndentStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id, material_code=code,
        qty_needed=qty, unit=unit, required_by_date=needed_by, section_name=typed,
        section_id=section.section_id if section else None, wbs_code=wbs,
        urgency_level=parsed.urgency_level or "NORMAL", timestamp=timestamp)
    with acting_as(conn, sender.user_id):
        insert_model(conn, model)
    if section:
        return Outcome([build_card(conn, load_own_staging(conn, sender, STREAM, staging_id))],
                       project_id, TABLE, staging_id)
    return Outcome([cards.section_list(STREAM, staging_id, typed, [r.section for r in match.ranked])],
                   project_id, TABLE, staging_id)


def section_options(conn, row: dict) -> list:
    return stream_flow.section_options(conn, row)


def pick_section(conn, sender: Sender, staging_id: UUID, section_id: str) -> Outcome:
    return stream_flow.pick_section(conn, sender, STREAM, staging_id, section_id, build_card)


def confirm(conn, sender: Sender, staging_id: UUID) -> Outcome:
    return stream_flow.confirm(
        conn, sender, STREAM, staging_id,
        receipt=lambda r: f"✅ Confirmed indent for {r['qty_needed']} {r['unit']} of {r['material_code']}. "
                          "Sent to the office to raise the RFQ / PO.")
