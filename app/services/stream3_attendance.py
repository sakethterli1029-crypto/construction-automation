"""Stream #3 Labour & Subcontractor Attendance: parsed text -> PENDING -> CONFIRMED.

Headcounts are typed by the supervisor (provenance-checked); a live group photo is stored
only as headcount_photo_proof and is never counted by a model. morning_muster_headcount,
wbs_allocated_headcount and the optional gate_biometric_headcount stay separate numbers.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import site_date
from app.engine.settlement import headcount_variance
from app.matching.section_matcher import match_section
from app.models.stream3_attendance import AttendanceStaging
from app.parsing.guards import ParseRejected, check_provenance, parse_headcount, parse_qty, parse_site_date
from app.parsing.schemas import ParsedAttendance
from app.services import cards, stream_flow
from app.services.common import (
    Outcome, Sender, UserError, load_own_staging, project_sections, resolve_wbs, section_aliases, section_name_of,
)
from app.services.stream2_material import _best_unique

TABLE = "attendance_staging"
STREAM = "AT"
DEFAULT_SHIFT_HOURS = Decimal("8")


def _trades(conn, project_id: str) -> dict:
    return {r["trade"]: r["standard_daily_wage_rate"] for r in fetch_all(
        conn, "SELECT trade, standard_daily_wage_rate FROM public.trade_wage_rates WHERE project_id = %s", (project_id,))}


def build_card(conn, row: dict):
    pid = row["project_id"]
    variance = headcount_variance(row["morning_muster_headcount"], row["wbs_allocated_headcount"])
    who = row["employment_type"].replace("_", " ").title()
    if row["subcontractor_id"]:
        who += f" ({row['subcontractor_id']})"
    lines = [
        "*Attendance: please check*",
        f"Date: {row['attendance_date']:%d-%b-%Y}",
        f"Section: {section_name_of(conn, pid, row['section_id'])}",
        f"Crew: {who}, {row['trade']}",
        f"Morning muster: {row['morning_muster_headcount']}",
        f"Allocated to work: {row['wbs_allocated_headcount']}",
    ]
    if row["gate_biometric_headcount"] is not None:
        lines.append(f"Gate biometric: {row['gate_biometric_headcount']}")
    lines.append(f"Shift: {row['shift_hours']} h")
    if variance != 0:
        lines.append(f"⚠ Muster vs allocated differ by {variance:+d}.")
    lines.append("Group photo: attached" if row["headcount_photo_proof"] else "Group photo: none")
    return cards.confirm_card(STREAM, row["staging_id"], lines)


def create_draft(conn, sender: Sender, project_id: str, parsed: ParsedAttendance, source_text: str,
                 timestamp: datetime, photo_path: Optional[str], staging_id: UUID) -> Outcome:
    ref_day = site_date(timestamp)
    sub_id = (parsed.subcontractor_id or "").strip().upper() or None
    if sub_id and not fetch_one(conn, """SELECT 1 FROM public.project_subcontractors
                                         WHERE project_id = %s AND subcontractor_id = %s""", (project_id, sub_id)):
        raise UserError(f"Subcontractor {sub_id} is not registered on this project.")
    employment = parsed.employment_type or ("SUBCONTRACTOR" if sub_id else "IN_HOUSE_DAILY_WAGE")
    if employment == "SUBCONTRACTOR" and not sub_id:
        raise UserError("Which subcontractor's crew is this? Please include the subcontractor id, e.g. SC-01.")
    if employment == "IN_HOUSE_DAILY_WAGE" and sub_id:
        raise UserError("A subcontractor id was given for an in-house crew. Please resend one or the other.")

    # numbers must have been typed; one typed number cannot justify two different fields
    values = {"morning_muster_headcount": parsed.morning_muster_headcount,
              "gate_biometric_headcount": parsed.gate_biometric_headcount,
              "wbs_allocated_headcount": parsed.wbs_allocated_headcount, "shift_hours": parsed.shift_hours}
    check_provenance(values, source_text, [sub_id or "", parsed.section_name or "", parsed.wbs_code or ""])
    muster = parse_headcount(parsed.morning_muster_headcount)
    if muster is None:
        raise UserError("How many workers mustered this morning? e.g. 'mason 12 blk a fl1'.")
    allocated = parse_headcount(parsed.wbs_allocated_headcount)
    note = ""
    if allocated is None:           # deterministic default, shown on the card for the sender to check
        allocated = muster
        note = "Allocated headcount not stated: taken as equal to the muster."
    biometric = parse_headcount(parsed.gate_biometric_headcount)
    shift = parse_qty(parsed.shift_hours)[0] if parsed.shift_hours else DEFAULT_SHIFT_HOURS
    if shift is None or not 0 < shift <= 24:
        raise ParseRejected("Shift hours must be between 0 and 24.")

    trades = _trades(conn, project_id)
    typed_trade = (parsed.trade or "").strip()
    if not typed_trade:
        raise UserError("Which trade is this crew (e.g. mason, helper, bar bender)?")
    trade = next((t for t in trades if t.lower() == typed_trade.lower()), None) or _best_unique(
        typed_trade, {t: t for t in trades})
    if trade is None:
        if employment == "IN_HOUSE_DAILY_WAGE":
            raise UserError("I do not have a wage rate for that trade. Known trades: " + ", ".join(sorted(trades)))
        trade = typed_trade.upper()[:40]

    day = parse_site_date(parsed.attendance_date, ref_day, future=False) or ref_day
    if day > ref_day:
        raise ParseRejected("Attendance cannot be dated in the future.")

    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    typed = (parsed.section_name or "(not stated)").strip()[:120]
    section = match.matched
    wbs = resolve_wbs(conn, project_id, parsed.wbs_code, section.section_id if section else None)
    model = AttendanceStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id, attendance_date=day,
        employment_type=employment, subcontractor_id=sub_id, trade=trade, morning_muster_headcount=muster,
        gate_biometric_headcount=biometric, wbs_allocated_headcount=allocated, headcount_photo_proof=photo_path,
        shift_hours=shift, section_name=typed, section_id=section.section_id if section else None, wbs_code=wbs,
        timestamp=timestamp)
    with acting_as(conn, sender.user_id):
        insert_model(conn, model)
    if section:
        card = build_card(conn, load_own_staging(conn, sender, STREAM, staging_id))
        if note:
            card = cards.confirm_card(STREAM, staging_id, [card.body, note])
        return Outcome([card], project_id, TABLE, staging_id)
    return Outcome([cards.section_list(STREAM, staging_id, typed, [r.section for r in match.ranked])],
                   project_id, TABLE, staging_id)


def _already_recorded(conn, row: dict) -> None:
    """The same crew on the same day in the same section is entered once."""
    dup = fetch_one(conn, """
        SELECT 1 FROM public.attendance_staging
        WHERE project_id = %(p)s AND staging_id <> %(s)s AND attendance_date = %(d)s AND trade = %(t)s
          AND employment_type = %(e)s AND subcontractor_id IS NOT DISTINCT FROM %(sub)s
          AND section_id = %(sec)s AND entry_confirmation_status = 'CONFIRMED'""",
                    {"p": row["project_id"], "s": row["staging_id"], "d": row["attendance_date"], "t": row["trade"],
                     "e": row["employment_type"], "sub": row["subcontractor_id"], "sec": row["section_id"]})
    if dup:
        raise UserError("⛔ This crew's attendance for that day and section is already recorded.")


def section_options(conn, row: dict) -> list:
    return stream_flow.section_options(conn, row)


def pick_section(conn, sender: Sender, staging_id: UUID, section_id: str) -> Outcome:
    return stream_flow.pick_section(conn, sender, STREAM, staging_id, section_id, build_card)


def confirm(conn, sender: Sender, staging_id: UUID) -> Outcome:
    return stream_flow.confirm(
        conn, sender, STREAM, staging_id, validate=_already_recorded,
        receipt=lambda r: (f"✅ Confirmed attendance: {r['trade']} muster {r['morning_muster_headcount']} on "
                           f"{r['attendance_date']:%d-%b}. Sent to the office for the register."))
