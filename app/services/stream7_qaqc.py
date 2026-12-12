"""Stream #7 QA/QC: slump, ITP checklist and cube-test results: parsed text/photo -> PENDING -> CONFIRMED.

Strength and age must be typed (a lab-slip photo is only stored as proof; nothing is read from it).
PASS / FAIL is decided by app.engine.qaqc and only previewed here; the billing hold itself is applied
at office approval (app.services.promotion.approve_qa_qc) and released only by a Director NCR closure.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.qaqc import cube_result_status
from app.matching.section_matcher import match_section
from app.models.stream7_qaqc import QaQcStaging
from app.parsing.guards import ParseRejected, check_provenance, parse_qty
from app.parsing.schemas import ParsedQaQc
from app.services import cards, stream_flow
from app.services.common import (
    ListReply, Outcome, Sender, UserError, load_own_staging, project_sections, require_pending, section_aliases,
    section_name_of,
)

TABLE = "qa_qc_staging"
STREAM = "QC"
DEFAULT_INTERVALS = (7, 28)
NOT_OK = {"NOT OK", "NOTOK", "FAIL", "FAILED", "NO", "REJECT", "REJECTED"}


def itp(conn, project_id: str, boq_item_code: str) -> Optional[dict]:
    return fetch_one(conn, """SELECT * FROM public.itp_quality_baselines
                              WHERE project_id = %s AND boq_item_code = %s""", (project_id, boq_item_code))


def open_pours(conn, project_id: str, section_id: str, age: int, boq_item_code: Optional[str] = None,
               exclude_staging_id: Optional[UUID] = None) -> list:
    """Pours of the section that have no cube result entered yet for this test age, oldest first."""
    return fetch_all(conn, """
        SELECT p.* FROM public.pour_batches p
        WHERE p.project_id = %(p)s AND p.section_id = %(s)s
          AND (%(b)s::text IS NULL OR p.boq_item_code = %(b)s)
          AND NOT EXISTS (SELECT 1 FROM public.qa_qc_staging q
                          WHERE q.pour_batch_id = p.pour_batch_id AND q.cube_test_age_days = %(a)s
                            AND q.compressive_strength_mpa IS NOT NULL
                            AND q.entry_confirmation_status <> 'REJECTED'
                            AND (%(x)s::uuid IS NULL OR q.staging_id <> %(x)s))
        ORDER BY p.pour_date, p.pour_batch_id""",
                     {"p": project_id, "s": section_id, "b": boq_item_code, "a": age, "x": exclude_staging_id})


def _preview(conn, row: dict) -> list:
    if row["compressive_strength_mpa"] is None or row["pour_batch_id"] is None:
        return []
    pour = fetch_one(conn, "SELECT boq_item_code FROM public.pour_batches WHERE pour_batch_id = %s",
                     (row["pour_batch_id"],))
    base = itp(conn, row["project_id"], pour["boq_item_code"])
    if base is None or base["target_characteristic_strength_mpa"] is None:
        return ["ℹ No target strength is set for this item; the office will check the result."]
    result = cube_result_status(row["compressive_strength_mpa"], base["target_characteristic_strength_mpa"],
                                row["cube_test_age_days"], base["test_intervals_days"])
    target = base["target_characteristic_strength_mpa"]
    if result.holds_billing:
        return [f"⚠ {row['compressive_strength_mpa']} MPa is below the {target} MPa target "
                f"(short by {result.shortfall_mpa}). This pour's billing will be held until the NCR is closed."]
    if result.early_age_low_flag:
        return [f"⚠ {row['compressive_strength_mpa']} MPa at {row['cube_test_age_days']} days looks low "
                f"against the {target} MPa target. The final result decides."]
    if result.is_final_age:
        return [f"Meets the {target} MPa target."]
    return [f"Early-age result is above the usual range for the {target} MPa target."]


def build_card(conn, row: dict):
    pid = row["project_id"]
    lines = ["*QA/QC entry: please check*", f"Section: {section_name_of(conn, pid, row['section_id'])}"]
    if row["pour_batch_id"]:
        pour = fetch_one(conn, "SELECT boq_item_code, pour_date FROM public.pour_batches WHERE pour_batch_id = %s",
                         (row["pour_batch_id"],))
        lines.append(f"Pour: {pour['boq_item_code']} of {pour['pour_date']:%d-%b-%Y}")
    elif row["boq_item_code"]:
        lines.append(f"Item: {row['boq_item_code']}")
    if row["slump_mm"] is not None:
        lines.append(f"Slump: {row['slump_mm']} mm")
    if row["compressive_strength_mpa"] is not None:
        lines.append(f"Cube strength: {row['compressive_strength_mpa']} MPa at {row['cube_test_age_days']} days")
        lines.extend(_preview(conn, row))
    checklist = row["itp_checklist_responses"] or {}
    if checklist:
        bad = [k for k, v in checklist.items() if str(v).strip().upper() in NOT_OK]
        lines.append(f"Checklist: {len(checklist)} items" + (f", NOT OK: {', '.join(bad)}" if bad else ""))
    lines.append("Lab slip photo: attached" if row["lab_slip_photo"] else "Lab slip photo: none")
    return cards.confirm_card(STREAM, row["staging_id"], lines)


def _pour_list(staging_id: UUID, pours: list, age: int) -> ListReply:
    rows = tuple((f"POUR:QC:{staging_id}:{p['pour_batch_id']}", f"{p['boq_item_code']} {p['pour_date']:%d-%b}"[:24],
                  f"Poured {p['pour_date']:%d-%b-%Y}") for p in pours[:10])
    return ListReply(f"Which pour is this {age}-day cube result for?", "Pick pour", rows)


def _attach_pour(conn, sender: Sender, row: dict):
    """Link a cube result to its pour. Returns the next reply: card, or a pour list when ambiguous."""
    if row["compressive_strength_mpa"] is None or row["pour_batch_id"] is not None:
        return build_card(conn, row)
    pours = open_pours(conn, row["project_id"], row["section_id"], row["cube_test_age_days"], row["boq_item_code"],
                       row["staging_id"])
    if not pours:
        raise UserError("I could not find a pour in that section waiting for this cube result. "
                        "Please check the section and the test age.")
    if len(pours) > 1:
        return _pour_list(row["staging_id"], pours, row["cube_test_age_days"])
    conn.execute("UPDATE public.qa_qc_staging SET pour_batch_id = %s, boq_item_code = %s WHERE staging_id = %s",
                 (pours[0]["pour_batch_id"], pours[0]["boq_item_code"], row["staging_id"]))
    return build_card(conn, {**row, "pour_batch_id": pours[0]["pour_batch_id"],
                             "boq_item_code": pours[0]["boq_item_code"]})


def create_draft(conn, sender: Sender, project_id: str, parsed: ParsedQaQc, source_text: str, timestamp: datetime,
                 photo_path: Optional[str], staging_id: UUID) -> Outcome:
    check_provenance({"slump_mm": parsed.slump_mm, "cube_test_age_days": parsed.cube_test_age_days,
                      "compressive_strength_mpa": parsed.compressive_strength_mpa}, source_text,
                     [parsed.section_name or "", parsed.boq_item_code or ""])
    slump = parse_qty(parsed.slump_mm)[0] if parsed.slump_mm else None
    strength = parse_qty(parsed.compressive_strength_mpa)[0] if parsed.compressive_strength_mpa else None
    age = None
    if parsed.cube_test_age_days:
        age_qty = parse_qty(parsed.cube_test_age_days)[0]
        if age_qty != age_qty.to_integral_value() or age_qty <= 0:
            raise ParseRejected("Cube test age must be a whole number of days, e.g. 7 or 28.")
        age = int(age_qty)
    if strength is not None and age is None:
        raise UserError("Which day is this cube result (7 or 28 days)?")
    if strength is not None and strength < 0:
        raise ParseRejected("Strength cannot be negative.")
    checklist = {i.item.strip()[:80]: i.response.strip()[:40] for i in parsed.checklist if i.item.strip()} or None
    if slump is None and strength is None and checklist is None:
        raise UserError("Send a slump, a cube result or the checklist, e.g. 'slump 100 blk a fl1 slab' or "
                        "'cube 28 day 31.5 blk a fl1 slab'.")
    boq = (parsed.boq_item_code or "").strip().upper() or None
    if boq and not fetch_one(conn, "SELECT 1 FROM public.master_boq WHERE project_id = %s AND boq_item_code = %s",
                             (project_id, boq)):
        raise UserError(f"{boq} is not a BOQ item of this project.")
    if boq is None and strength is None:
        raise UserError("Which BOQ item is this for (e.g. RCC-M25)?")

    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    typed = (parsed.section_name or "(not stated)").strip()[:120]
    section = match.matched
    model = QaQcStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id, section_name=typed,
        section_id=section.section_id if section else None, boq_item_code=boq, itp_checklist_responses=checklist,
        slump_mm=slump, cube_test_age_days=age, compressive_strength_mpa=strength, lab_slip_photo=photo_path,
        timestamp=timestamp)
    if section is not None and strength is not None:        # fail before saving if there is nothing to link to
        if not open_pours(conn, project_id, section.section_id, age, boq):
            raise UserError("I could not find a pour in that section waiting for this cube result. "
                            "Please check the section and the test age.")
    with acting_as(conn, sender.user_id):
        insert_model(conn, model)
    if section is None:
        return Outcome([cards.section_list(STREAM, staging_id, typed, [r.section for r in match.ranked])],
                       project_id, TABLE, staging_id)
    with conn.transaction():
        reply = _attach_pour(conn, sender, load_own_staging(conn, sender, STREAM, staging_id, for_update=True))
    return Outcome([reply], project_id, TABLE, staging_id)


def section_options(conn, row: dict) -> list:
    return stream_flow.section_options(conn, row)


def pick_section(conn, sender: Sender, staging_id: UUID, section_id: str) -> Outcome:
    with conn.transaction():
        row = load_own_staging(conn, sender, STREAM, staging_id, for_update=True)
        require_pending(row)
        if section_id not in {s.section_id for s in project_sections(conn, row["project_id"])}:
            raise UserError("That section is not part of this project.")
        conn.execute("UPDATE public.qa_qc_staging SET section_id = %s WHERE staging_id = %s", (section_id, staging_id))
        reply = _attach_pour(conn, sender, {**row, "section_id": section_id})
    return Outcome([reply], row["project_id"], TABLE, staging_id)


def pick_pour(conn, sender: Sender, staging_id: UUID, pour_batch_id: UUID) -> Outcome:
    """[Pick pour] tap for a cube result that matched more than one pour."""
    with conn.transaction():
        row = load_own_staging(conn, sender, STREAM, staging_id, for_update=True)
        require_pending(row)
        pour = next((p for p in open_pours(conn, row["project_id"], row["section_id"], row["cube_test_age_days"],
                                           row["boq_item_code"], staging_id)
                     if p["pour_batch_id"] == pour_batch_id), None)
        if pour is None:
            raise UserError("That pour is not waiting for this result.")
        conn.execute("UPDATE public.qa_qc_staging SET pour_batch_id = %s, boq_item_code = %s WHERE staging_id = %s",
                     (pour_batch_id, pour["boq_item_code"], staging_id))
        reply = build_card(conn, {**row, "pour_batch_id": pour_batch_id, "boq_item_code": pour["boq_item_code"]})
    return Outcome([reply], row["project_id"], TABLE, staging_id)


def _validate(conn, row: dict) -> None:
    if row["compressive_strength_mpa"] is not None and row["pour_batch_id"] is None:
        raise UserError("Please pick the pour for this cube result first.")
    if row["boq_item_code"] is None:
        raise UserError("Which BOQ item is this for?")
    if row["compressive_strength_mpa"] is not None and fetch_one(conn, """
            SELECT 1 FROM public.qa_qc_staging WHERE pour_batch_id = %s AND cube_test_age_days = %s
              AND staging_id <> %s AND compressive_strength_mpa IS NOT NULL
              AND entry_confirmation_status = 'CONFIRMED'""",
                                                                 (row["pour_batch_id"], row["cube_test_age_days"],
                                                                  row["staging_id"])):
        raise UserError("⛔ A result for this pour and test age is already recorded.")


def confirm(conn, sender: Sender, staging_id: UUID) -> Outcome:
    return stream_flow.confirm(
        conn, sender, STREAM, staging_id, validate=_validate,
        receipt=lambda r: "✅ Confirmed QA/QC entry"
                          + (f" ({r['cube_test_age_days']}-day cube {r['compressive_strength_mpa']} MPa)"
                             if r["compressive_strength_mpa"] is not None else "")
                          + ". Sent to the office for approval.")
