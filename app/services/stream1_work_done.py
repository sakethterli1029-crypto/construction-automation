"""Stream #1 Work Done & Measurements: parsed text -> PENDING -> CONFIRMED.

All quantities and ceiling checks come from app.engine.measurement.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import ZERO
from app.engine.errors import NegativeCumulativeQtyError
from app.engine.measurement import MeasurementCheck, check_measurement, compute_line_qty, signed_qty
from app.matching.section_matcher import match_section
from app.models.stream1_work_done import WorkDoneStaging
from app.parsing.guards import (
    ParseRejected, check_provenance, number_tokens, parse_length_m, parse_qty, split_value,
)
from app.parsing.schemas import ParsedWorkDone
from app.services import cards
from app.services.qaqc_lock import register_pour_if_structural
from app.services.common import (
    Outcome, Sender, TextReply, UserError, load_own_staging, project_sections, require_pending,
    section_aliases, section_name_of, single_wbs_code,
)

TABLE = "work_done_staging"


def lock_section_item(conn, project_id: str, section_id: str, boq_item_code: str) -> None:
    """Serialize ceiling checks for one (section, item) until the transaction ends."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                 (f"emb:{project_id}:{section_id}:{boq_item_code}",))


def _row_qty(row: dict) -> Decimal:
    return compute_line_qty(row["length_m"], row["breadth_m"], row["depth_or_height_m"], row["count_or_raw_qty"])


def prior_cumulative_qty(conn, project_id: str, section_id: str, boq_item_code: str,
                         include_confirmed_staging: bool = True) -> Decimal:
    """opening_executed_qty + eMB rows (not REJECTED) + confirmed entries still
    awaiting office approval (they already consume the ceiling)."""
    key = (project_id, section_id, boq_item_code)
    opening = fetch_one(conn, """SELECT opening_executed_qty FROM public.cutover_section_boq_baseline
                                 WHERE project_id = %s AND section_id = %s AND boq_item_code = %s""", key)
    total = opening["opening_executed_qty"] if opening else ZERO
    for r in fetch_all(conn, """SELECT computed_qty, entry_type FROM public.emb_entries
                                WHERE project_id = %s AND section_id = %s AND boq_item_code = %s
                                  AND billing_engineer_emb_approval <> 'REJECTED'""", key):
        total += signed_qty(r["computed_qty"], r["entry_type"])
    if include_confirmed_staging:
        for r in fetch_all(conn, """
                SELECT * FROM public.work_done_staging s
                WHERE s.project_id = %s AND s.section_id = %s AND s.boq_item_code = %s
                  AND s.entry_confirmation_status = 'CONFIRMED'
                  AND NOT EXISTS (SELECT 1 FROM public.emb_entries e WHERE e.staging_id = s.staging_id)""", key):
            total += signed_qty(_row_qty(r), r["entry_type"])
    return total


def section_ceiling(conn, project_id: str, section_id: str, boq_item_code: str) -> Decimal:
    row = fetch_one(conn, """SELECT section_allocated_qty_ceiling FROM public.section_boq_allocations
                             WHERE project_id = %s AND section_id = %s AND boq_item_code = %s""",
                    (project_id, section_id, boq_item_code))
    if row is None:
        raise UserError(f"{boq_item_code} is not allocated to that section.")
    return row["section_allocated_qty_ceiling"]


def _ceiling_check(conn, row: dict) -> MeasurementCheck:
    key = (row["project_id"], row["section_id"], row["boq_item_code"])
    return check_measurement(max(prior_cumulative_qty(conn, *key), ZERO), _row_qty(row), row["entry_type"],
                             section_ceiling(conn, *key), reject_breach=False)


def build_card(conn, row: dict):
    item = fetch_one(conn, """SELECT item_description FROM public.master_boq
                              WHERE project_id = %s AND boq_item_code = %s""",
                     (row["project_id"], row["boq_item_code"]))
    unit = row["unit"]
    factors = " x ".join(
        f"{label} {value}" for label, value in (
            ("Nos", row["count_or_raw_qty"]), ("L", row["length_m"]), ("B", row["breadth_m"]),
            ("D", row["depth_or_height_m"])) if value is not None)
    lines = [
        "*Work done: please check*",
        f"Section: {section_name_of(conn, row['project_id'], row['section_id'])}",
        f"Item: {row['boq_item_code']} - {item['item_description'][:80]}",
        f"Type: {row['entry_type']}",
        f"Measurement: {factors}",
        f"Quantity: {_row_qty(row)} {unit}",
    ]
    can_confirm = True
    try:
        check = _ceiling_check(conn, row)
    except NegativeCumulativeQtyError:
        lines.append("⛔ This DEDUCT is larger than the work recorded in this section. Cannot confirm.")
        can_confirm = False
    else:
        lines.append(f"Section total after this: {check.cumulative_qty} of "
                     f"{check.section_allocated_qty_ceiling} {unit}")
        if check.breach:
            lines.append(f"⛔ Exceeds section ceiling by {-check.headroom_qty} {unit}. Cannot confirm.")
            can_confirm = False
    lines.append("Photo: attached" if row["live_photo_proof"] else "Photo: none")
    return cards.confirm_card("WD", row["staging_id"], lines, can_confirm)


def create_draft(conn, sender: Sender, project_id: str, parsed: ParsedWorkDone, source_text: str,
                 timestamp: datetime, photo_path: Optional[str], staging_id: UUID) -> Outcome:
    code = (parsed.boq_item_code or "").strip().upper()
    item = fetch_one(conn, "SELECT unit FROM public.master_boq WHERE project_id = %s AND boq_item_code = %s",
                     (project_id, code))
    if item is None:
        raise UserError("Please include the BOQ item code, e.g. 'blk a fdn EW-BKF-01 24 x 12 x 0.6'.")

    values = {
        "length_m": parsed.length_m, "breadth_m": parsed.breadth_m,
        "depth_or_height_m": parsed.depth_or_height_m, "count_or_raw_qty": parsed.count_or_raw_qty,
    }
    ignore = [code, parsed.section_name or ""]
    # An unstated count of 1 changes nothing: drop it rather than reject.
    count = values["count_or_raw_qty"]
    if count is not None and split_value(count)[0] == 1 and number_tokens(source_text, ignore)[Decimal(1)] == 0:
        values["count_or_raw_qty"] = None
    check_provenance(values, source_text, ignore)
    length = parse_length_m(values["length_m"], source_text)
    breadth = parse_length_m(values["breadth_m"], source_text)
    depth = parse_length_m(values["depth_or_height_m"], source_text)
    raw_qty, _ = parse_qty(values["count_or_raw_qty"])
    if all(v is None for v in (length, breadth, depth, raw_qty)):
        raise ParseRejected("I could not find any measurement. Send L x B x D or a quantity.")
    if compute_line_qty(length, breadth, depth, raw_qty) <= 0:
        raise ParseRejected("The measured quantity is zero. Please check the dimensions.")

    subcontractor = None
    if parsed.subcontractor_id:
        found = fetch_one(conn, """SELECT subcontractor_id FROM public.project_subcontractors
                                   WHERE project_id = %s AND subcontractor_id = %s""",
                          (project_id, parsed.subcontractor_id.strip().upper()))
        subcontractor = found["subcontractor_id"] if found else None

    allowed = {s.section_id for s in project_sections(conn, project_id, code)}
    if not allowed:
        raise UserError(f"{code} has no section allocation in this project. Please check with the office.")
    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    section = match.matched if match.matched and match.matched.section_id in allowed else None
    typed = (parsed.section_name or "(not stated)").strip()[:120]

    model = WorkDoneStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id,
        section_name=typed, section_id=section.section_id if section else None,
        wbs_code=single_wbs_code(conn, project_id, section.section_id, code) if section else None,
        boq_item_code=code, entry_type=parsed.entry_type, subcontractor_id=subcontractor,
        length_m=length, breadth_m=breadth, depth_or_height_m=depth, count_or_raw_qty=raw_qty,
        unit=item["unit"], live_photo_proof=photo_path, timestamp=timestamp,
    )
    with acting_as(conn, sender.user_id):  # Security Lock #5: field insert goes through RLS
        insert_model(conn, model)

    if section:
        reply = build_card(conn, load_own_staging(conn, sender, "WD", staging_id))
    else:
        note = f"{match.matched.section_name} has no {code} allocation." if match.matched else ""
        options = [r.section for r in match.ranked if r.section.section_id in allowed]
        reply = cards.section_list("WD", staging_id, typed, options, note=note)
    return Outcome([reply], project_id, TABLE, staging_id)


def section_options(conn, row: dict) -> list:
    """Valid sections for this staging row, best match first."""
    allowed = {s.section_id for s in project_sections(conn, row["project_id"], row["boq_item_code"])}
    match = match_section(row["section_name"], project_sections(conn, row["project_id"]),
                          section_aliases(row["project_id"]))
    return [r.section for r in match.ranked if r.section.section_id in allowed]


def pick_section(conn, sender: Sender, staging_id: UUID, section_id: str) -> Outcome:
    with conn.transaction():
        row = load_own_staging(conn, sender, "WD", staging_id, for_update=True)
        require_pending(row)
        if section_id not in {s.section_id for s in project_sections(conn, row["project_id"], row["boq_item_code"])}:
            raise UserError("That section is not valid for this item.")
        wbs = single_wbs_code(conn, row["project_id"], section_id, row["boq_item_code"])
        conn.execute("UPDATE public.work_done_staging SET section_id = %s, wbs_code = %s WHERE staging_id = %s",
                     (section_id, wbs, staging_id))
        reply = build_card(conn, {**row, "section_id": section_id, "wbs_code": wbs})
    return Outcome([reply], row["project_id"], TABLE, staging_id)


def confirm(conn, sender: Sender, staging_id: UUID) -> Outcome:
    with conn.transaction():
        row = load_own_staging(conn, sender, "WD", staging_id, for_update=True)
        require_pending(row)
        if row["section_id"] is None:
            raise UserError("Please pick the section from the list first.")
        lock_section_item(conn, row["project_id"], row["section_id"], row["boq_item_code"])
        try:
            check = _ceiling_check(conn, row)
        except NegativeCumulativeQtyError:
            return Outcome([build_card(conn, row)], row["project_id"], TABLE, staging_id, "negative cumulative")
        if check.breach:
            return Outcome([build_card(conn, row)], row["project_id"], TABLE, staging_id,
                           f"section ceiling breach by {-check.headroom_qty}")
        conn.execute("UPDATE public.work_done_staging SET entry_confirmation_status = 'CONFIRMED' "
                     "WHERE staging_id = %s", (staging_id,))
        register_pour_if_structural(conn, row)      # RCC-* ADD: pour_batch_id + Day 7/28 cube reminders
    receipt = TextReply(f"✅ Confirmed: {check.computed_qty} {row['unit']} of {row['boq_item_code']}. "
                        "Sent to the billing engineer for eMB approval.")
    return Outcome([receipt], row["project_id"], TABLE, staging_id)
