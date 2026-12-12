"""Stream #2 Material Inward (challan) and daily Issue: parsed -> PENDING -> CONFIRMED.

Unit normalization uses app.engine.inventory.normalize_movement.
"""
import re
from datetime import datetime
from typing import Dict, Optional
from uuid import UUID

import psycopg
from rapidfuzz import fuzz, utils

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import IST, q3
from app.engine.inventory import normalize_movement
from app.matching.section_matcher import match_section
from app.models.stream2_material import MaterialInwardStaging, MaterialIssueStaging
from app.parsing.guards import (
    ParseRejected, check_provenance, parse_money, parse_qty, parse_weight_kg, resolve_unit,
)
from app.parsing.prompts import load_glossary
from app.parsing.schemas import ParsedChallan, ParsedMaterialIssue
from app.services import cards
from app.services.common import (
    ListReply, Outcome, Sender, TextReply, UserError, load_own_staging, project_sections, require_pending,
    section_aliases, section_name_of,
)
from app.services.stock_status import site_stock

ISSUE_TABLE = "material_issue_staging"
INWARD_TABLE = "material_inward_staging"
MATCH_THRESHOLD = 85
LOW_CONFIDENCE = 0.85
SCORED_FIELDS = ("challan_no", "vendor_name", "po_number", "material_text", "qty_received", "unit",
                 "weighbridge_net_weight", "fuel_rate_per_liter")


def _best_unique(query: str, choices: Dict[str, str]) -> Optional[str]:
    """Key of the only choice scoring >= 85 and clearly ahead; else None."""
    scored = sorted(((fuzz.token_set_ratio(query, text, processor=utils.default_process), key)
                     for key, text in choices.items()), reverse=True)
    if not scored or scored[0][0] < MATCH_THRESHOLD:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 5:
        return None
    return scored[0][1]


def resolve_material(conn, project_id: str, code: Optional[str], text: Optional[str]) -> dict:
    materials = {r["material_code"]: r for r in fetch_all(
        conn, "SELECT material_code, material_name, base_material_unit FROM public.materials WHERE project_id = %s",
        (project_id,))}
    code = (code or "").strip().upper()
    if code in materials:
        return materials[code]
    if text:
        expanded = text.lower()
        for alias, meaning in load_glossary()["hinglish_aliases"].items():
            expanded = re.sub(rf"\b{re.escape(alias)}\b", meaning, expanded)
        key = _best_unique(expanded, {c: m["material_name"] for c, m in materials.items()})
        if key:
            return materials[key]
    options = ", ".join(sorted(materials))
    raise UserError(f"Which material is it? Please resend with the material code: {options}")


def conversions(conn, project_id: str, material_code: str) -> dict:
    return {r["from_unit"]: r["unit_conversion_factor"] for r in fetch_all(
        conn, """SELECT from_unit, unit_conversion_factor FROM public.material_unit_conversions
                 WHERE project_id = %s AND material_code = %s""", (project_id, material_code))}


def _material(conn, project_id: str, material_code: str) -> dict:
    return fetch_one(conn, """SELECT material_name, base_material_unit FROM public.materials
                              WHERE project_id = %s AND material_code = %s""", (project_id, material_code))


# ---------------------------------------------------------------------------
# Daily issue / consumption
# ---------------------------------------------------------------------------
def build_issue_card(conn, row: dict):
    project_id, code = row["project_id"], row["material_code"]
    material = _material(conn, project_id, code)
    _, base_qty = normalize_movement(conversions(conn, project_id, code),
                                     row["qty_issued_or_consumed"], row["unit"])
    stock = site_stock(conn, project_id, code)
    base = material["base_material_unit"]
    lines = [
        "*Material issue: please check*",
        f"Section: {section_name_of(conn, project_id, row['section_id'])}",
        f"Material: {material['material_name']} ({code})",
        f"Quantity: {row['qty_issued_or_consumed']} {row['unit']} = {base_qty} {base}",
        f"Approved stock on site: {stock} {base}",
    ]
    if base_qty > stock:
        lines.append(f"⚠ Issue is {q3(base_qty - stock)} {base} more than approved stock.")
    return cards.confirm_card("MI", row["staging_id"], lines)


def create_issue_draft(conn, sender: Sender, project_id: str, parsed: ParsedMaterialIssue, source_text: str,
                       timestamp: datetime, staging_id: UUID) -> Outcome:
    material = resolve_material(conn, project_id, parsed.material_code, parsed.material_text)
    code = material["material_code"]
    if parsed.qty_issued_or_consumed is None:
        raise ParseRejected("How much was issued? e.g. '20 bori cement blk a fdn'.")
    check_provenance({"qty_issued_or_consumed": parsed.qty_issued_or_consumed}, source_text,
                     [code, parsed.section_name or ""])
    qty, suffix = parse_qty(parsed.qty_issued_or_consumed)
    if qty <= 0:
        raise ParseRejected("Quantity must be more than zero.")
    available = conversions(conn, project_id, code)
    unit = resolve_unit(parsed.unit or suffix, set(available))

    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    typed = (parsed.section_name or "(not stated)").strip()[:120]
    model = MaterialIssueStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id,
        material_code=code, section_name=typed,
        section_id=match.matched.section_id if match.matched else None,
        qty_issued_or_consumed=qty, unit=unit, timestamp=timestamp,
    )
    with acting_as(conn, sender.user_id):
        insert_model(conn, model)
    if match.matched:
        reply = build_issue_card(conn, load_own_staging(conn, sender, "MI", staging_id))
    else:
        reply = cards.section_list("MI", staging_id, typed, [r.section for r in match.ranked])
    return Outcome([reply], project_id, ISSUE_TABLE, staging_id)


def issue_section_options(conn, row: dict) -> list:
    match = match_section(row["section_name"], project_sections(conn, row["project_id"]),
                          section_aliases(row["project_id"]))
    return [r.section for r in match.ranked]


def pick_issue_section(conn, sender: Sender, staging_id: UUID, section_id: str) -> Outcome:
    with conn.transaction():
        row = load_own_staging(conn, sender, "MI", staging_id, for_update=True)
        require_pending(row)
        if section_id not in {s.section_id for s in project_sections(conn, row["project_id"])}:
            raise UserError("That section is not part of this project.")
        conn.execute("UPDATE public.material_issue_staging SET section_id = %s WHERE staging_id = %s",
                     (section_id, staging_id))
        reply = build_issue_card(conn, {**row, "section_id": section_id})
    return Outcome([reply], row["project_id"], ISSUE_TABLE, staging_id)


def confirm_issue(conn, sender: Sender, staging_id: UUID) -> Outcome:
    with conn.transaction():
        row = load_own_staging(conn, sender, "MI", staging_id, for_update=True)
        require_pending(row)
        if row["section_id"] is None:
            raise UserError("Please pick the section from the list first.")
        conn.execute("UPDATE public.material_issue_staging SET entry_confirmation_status = 'CONFIRMED' "
                     "WHERE staging_id = %s", (staging_id,))
    reply = TextReply(f"✅ Confirmed issue of {row['qty_issued_or_consumed']} {row['unit']} "
                      f"{row['material_code']}. Stock updates after office approval.")
    return Outcome([reply], row["project_id"], ISSUE_TABLE, staging_id)


# ---------------------------------------------------------------------------
# Gate inward (Delivery Challan / weighbridge slip)
# ---------------------------------------------------------------------------
def _project_vendors(conn, project_id: str) -> list:
    return fetch_all(conn, """SELECT v.vendor_id, v.vendor_name, v.gstin FROM public.vendors v
                              JOIN public.projects p ON p.entity_or_division_id = v.entity_or_division_id
                              WHERE p.project_id = %s ORDER BY v.vendor_id""", (project_id,))


def resolve_vendor(vendors: list, parsed: ParsedChallan, po_vendor_id: Optional[str]) -> Optional[str]:
    """GSTIN (exact) -> vendor on the quoted PO -> unambiguous name match."""
    gstin = re.sub(r"\s", "", parsed.vendor_gstin or "").upper()
    for v in vendors:
        if gstin and v["gstin"] == gstin:
            return v["vendor_id"]
    if po_vendor_id:
        return po_vendor_id
    if parsed.vendor_name:
        return _best_unique(parsed.vendor_name, {v["vendor_id"]: v["vendor_name"] for v in vendors})
    return None


def _open_pos(conn, project_id: str, vendor_id: str, material_code: str) -> list:
    """PO numbers of this vendor with undelivered quantity of the material."""
    return [r["po_number"] for r in fetch_all(conn, """
        SELECT l.po_number FROM public.purchase_order_lines l
        JOIN public.purchase_orders po USING (project_id, po_number)
        WHERE l.project_id = %(p)s AND po.vendor_id = %(v)s AND l.material_code = %(m)s
          AND po.po_approval_status = 'APPROVED'
          AND l.po_qty > COALESCE((SELECT SUM(r.received_qty_base_unit) FROM public.material_receipts r
                                   WHERE r.project_id = l.project_id AND r.po_number = l.po_number
                                     AND r.material_code = l.material_code), 0)
        ORDER BY l.po_number""", {"p": project_id, "v": vendor_id, "m": material_code})]


def _duplicate_message(conn, project_id: str, vendor_id: str, challan_no: str) -> Optional[str]:
    row = fetch_one(conn, """
        SELECT delivery_timestamp, entry_confirmation_status AS status FROM public.material_inward_staging
        WHERE project_id = %(p)s AND vendor_id = %(v)s AND upper(challan_no) = %(c)s
          AND entry_confirmation_status <> 'REJECTED'
        UNION ALL
        SELECT delivery_timestamp, 'APPROVED' FROM public.material_receipts
        WHERE project_id = %(p)s AND vendor_id = %(v)s AND upper(challan_no) = %(c)s
        LIMIT 1""", {"p": project_id, "v": vendor_id, "c": challan_no})
    if row is None:
        return None
    when = row["delivery_timestamp"].astimezone(IST).strftime("%d-%b-%Y")
    return (f"⛔ Duplicate challan: {challan_no} from this vendor is already recorded on {when} "
            f"({row['status']}). Nothing was added.")


def build_inward_card(conn, row: dict, low_fields: tuple = (), note: str = ""):
    project_id, code = row["project_id"], row["material_code"]
    material = _material(conn, project_id, code)
    vendor = fetch_one(conn, "SELECT vendor_name FROM public.vendors WHERE vendor_id = %s", (row["vendor_id"],))
    _, base_qty = normalize_movement(conversions(conn, project_id, code), row["qty_received"], row["unit"],
                                     row["weighbridge_net_weight"])
    lines = [
        "*Material received: please check*",
        f"Challan: {row['challan_no']}",
        f"Vendor: {vendor['vendor_name']}",
        f"PO: {row['po_number'] or 'not linked'}",
        f"Material: {material['material_name']} ({code})",
    ]
    if row["qty_received"] is not None:
        lines.append(f"Quantity: {row['qty_received']} {row['unit']}")
    if row["weighbridge_net_weight"] is not None:
        lines.append(f"Weighbridge net: {row['weighbridge_net_weight']} KG")
    if row["fuel_rate_per_liter"] is not None:
        lines.append(f"Fuel rate: Rs {row['fuel_rate_per_liter']}/L")
    lines.append(f"Stock entry: {base_qty} {material['base_material_unit']}")
    if low_fields:
        lines.append("⚠ Hard to read, please verify: " + ", ".join(low_fields))
    if note:
        lines.append(note)
    return cards.confirm_card("IN", row["staging_id"], lines)


def _low_confidence_fields(parsed: ParsedChallan) -> tuple:
    scores = {c.field: c.confidence for c in parsed.field_confidences}
    return tuple(
        f"{name} ({int(scores[name] * 100)}%)" if name in scores else f"{name} (unscored)"
        for name in SCORED_FIELDS
        if getattr(parsed, name) is not None and scores.get(name, 0.0) < LOW_CONFIDENCE
    )


def create_inward_draft(conn, sender: Sender, project_id: str, parsed: ParsedChallan, source_text: Optional[str],
                        from_photo: bool, timestamp: datetime, photo_path: Optional[str], staging_id: UUID,
                        event_key: str, vendor_id: Optional[str] = None) -> Outcome:
    challan_no = (parsed.challan_no or "").strip().upper()
    if not challan_no:
        raise UserError("I could not read the challan number. Please send a clearer photo of the challan.")
    if not from_photo:  # typed by hand: numbers must be in the message
        check_provenance({"qty_received": parsed.qty_received,
                          "weighbridge_net_weight": parsed.weighbridge_net_weight},
                         source_text or "", [challan_no, parsed.po_number or "", parsed.material_code or ""])

    typed_po = (parsed.po_number or "").strip().upper()
    po = fetch_one(conn, "SELECT po_number, vendor_id FROM public.purchase_orders "
                         "WHERE project_id = %s AND po_number = %s AND po_approval_status = 'APPROVED'",
                         (project_id, typed_po)) if typed_po else None
    vendors = _project_vendors(conn, project_id)
    if vendor_id is not None and vendor_id not in {v["vendor_id"] for v in vendors}:
        raise UserError("That vendor is not registered.")
    vendor_id = vendor_id or resolve_vendor(vendors, parsed, po["vendor_id"] if po else None)
    if vendor_id is None:
        rows = tuple((f"VEN:{event_key}:{v['vendor_id']}", v["vendor_name"], v["vendor_name"]) for v in vendors[:10])
        return Outcome([ListReply(f"Which vendor sent challan {challan_no}?", "Pick vendor", rows)], project_id)

    duplicate = _duplicate_message(conn, project_id, vendor_id, challan_no)
    if duplicate:
        raise UserError(duplicate)

    material = resolve_material(conn, project_id, parsed.material_code, parsed.material_text)
    code = material["material_code"]
    available = conversions(conn, project_id, code)
    qty, suffix = parse_qty(parsed.qty_received)
    unit = resolve_unit(parsed.unit or suffix, set(available)) if qty is not None else None
    weight = parse_weight_kg(parsed.weighbridge_net_weight)
    if qty is None and weight is None:
        raise UserError("I could not read the quantity or weighbridge weight. Please send a clearer photo.")
    if (qty is not None and qty <= 0) or (weight is not None and weight <= 0):
        raise ParseRejected("Quantity must be more than zero.")
    normalize_movement(available, qty, unit, weight)  # fail now if no unit_conversion_factor

    po_number, note = None, ""
    if po and po["vendor_id"] == vendor_id and fetch_one(
            conn, """SELECT 1 FROM public.purchase_order_lines
                     WHERE project_id = %s AND po_number = %s AND material_code = %s""",
            (project_id, po["po_number"], code)):
        po_number = po["po_number"]
    elif typed_po:
        note = f"⚠ PO {typed_po} does not match this vendor and material, so no PO is linked."
    else:
        open_pos = _open_pos(conn, project_id, vendor_id, code)
        if len(open_pos) == 1:
            po_number = open_pos[0]
            note = "PO linked automatically (the only open PO for this vendor and material)."

    model = MaterialInwardStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id,
        challan_no=challan_no, vendor_id=vendor_id, po_number=po_number, material_code=code,
        qty_received=qty, unit=unit, weighbridge_net_weight=weight,
        fuel_rate_per_liter=parse_money(parsed.fuel_rate_per_liter),
        delivery_timestamp=timestamp, challan_photo=photo_path,
    )
    try:
        with acting_as(conn, sender.user_id):
            insert_model(conn, model)
    except psycopg.errors.UniqueViolation:  # a concurrent submission won the race
        raise UserError(f"⛔ Duplicate challan: {challan_no} from this vendor is already recorded.")

    low = _low_confidence_fields(parsed) if from_photo else ()
    reply = build_inward_card(conn, load_own_staging(conn, sender, "IN", staging_id), low, note)
    return Outcome([reply], project_id, INWARD_TABLE, staging_id)


def confirm_inward(conn, sender: Sender, staging_id: UUID) -> Outcome:
    with conn.transaction():
        row = load_own_staging(conn, sender, "IN", staging_id, for_update=True)
        require_pending(row)
        conn.execute("UPDATE public.material_inward_staging SET entry_confirmation_status = 'CONFIRMED' "
                     "WHERE staging_id = %s", (staging_id,))
    reply = TextReply(f"✅ Confirmed challan {row['challan_no']}. Stock updates after office approval.")
    return Outcome([reply], row["project_id"], INWARD_TABLE, staging_id)
