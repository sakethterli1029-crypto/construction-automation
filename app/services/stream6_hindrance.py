"""Stream #6 Hindrances & Scope Variations: parsed text/photo -> PENDING -> CONFIRMED.

downtime_hours is computed here from the typed clock times (never by the LLM). responsibility_party
is shown on the card for 1-tap confirmation; it decides EoT eligibility later (CLIENT / WEATHER only).
Variation quantities are only legal on `client_extra`; the signed VO rate is Director-only and is
never captured over WhatsApp.
"""
from datetime import datetime
from typing import Optional
from uuid import UUID

from app.db import acting_as, insert_model
from app.engine.decimal_utils import IST, site_date
from app.engine.eot import downtime_hours
from app.matching.section_matcher import match_section
from app.models.stream6_hindrance import HindranceStaging
from app.parsing.guards import ParseRejected, check_provenance, parse_clock_time, parse_qty, parse_site_date
from app.parsing.schemas import ParsedHindrance
from app.services import cards, stream_flow
from app.services.common import (
    Outcome, Sender, UserError, load_own_staging, project_sections, resolve_wbs, section_aliases, section_name_of,
)

TABLE = "hindrance_staging"
STREAM = "HV"
# Deterministic defaults; material_shortage can be the contractor's or the vendor's fault, so it must be stated.
DEFAULT_PARTY = {"rain": "WEATHER", "drawing_delay": "CLIENT", "client_extra": "CLIENT"}
EXCUSABLE = {"CLIENT", "WEATHER"}


def build_card(conn, row: dict):
    pid = row["project_id"]
    kind = row["hindrance_or_variation_type"]
    lines = [
        "*Hindrance: please check*",
        f"Type: {kind.replace('_', ' ')}",
        f"Section: {section_name_of(conn, pid, row['section_id'])}",
        f"Time: {row['start_time'].astimezone(IST):%d-%b %H:%M} to {row['end_time'].astimezone(IST):%H:%M} "
        f"= {row['downtime_hours']} h lost",
        f"Responsible party: {row['responsibility_party']}",
    ]
    if row["responsibility_party"] not in EXCUSABLE:
        lines.append("ℹ This will not count towards an Extension of Time.")
    if row["variation_executed_qty"] is not None:
        lines.append(f"Extra work executed: {row['variation_executed_qty']} {row['unit']}"
                     + (f" (ref {row['supporting_instruction_ref']})" if row["supporting_instruction_ref"] else ""))
    lines.append(f"Note: {row['description_text'][:160]}")
    lines.append("Photo: attached" if row["photo_proof"] else "Photo: none")
    return cards.confirm_card(STREAM, row["staging_id"], lines)


def create_draft(conn, sender: Sender, project_id: str, parsed: ParsedHindrance, source_text: str,
                 timestamp: datetime, photo_path: Optional[str], staging_id: UUID) -> Outcome:
    kind = parsed.hindrance_or_variation_type
    if kind is None:
        raise UserError("What stopped work: rain, drawing delay, material shortage or client extra work?")
    party = parsed.responsibility_party or DEFAULT_PARTY.get(kind)
    if party is None:
        raise UserError("Who is responsible for the material shortage: CONTRACTOR or VENDOR?")

    check_provenance({"variation_executed_qty": parsed.variation_executed_qty}, source_text,
                     [parsed.section_name or "", parsed.wbs_code or "", parsed.supporting_instruction_ref or ""])
    start_t, end_t = parse_clock_time(parsed.start_time), parse_clock_time(parsed.end_time)
    if start_t is None or end_t is None:
        raise UserError("Please tell me when it started and ended, e.g. 'rain 10am to 1pm'.")
    day = site_date(timestamp)
    start = datetime.combine(day, start_t, tzinfo=IST)
    end = datetime.combine(day, end_t, tzinfo=IST)
    if end < start:
        raise ParseRejected("The end time is before the start time. For a hindrance that crossed midnight, "
                            "please send one entry per day.")
    if end > timestamp:
        raise ParseRejected("The end time is in the future.")

    qty = unit = None
    if parsed.variation_executed_qty is not None:
        if kind != "client_extra":
            raise UserError("A variation quantity is only for client extra work.")
        qty, suffix = parse_qty(parsed.variation_executed_qty)
        if qty <= 0:
            raise ParseRejected("Variation quantity must be more than zero.")
        unit = (parsed.unit or suffix or "").strip()
        if not unit:
            raise UserError("What unit is the extra work in (cum, sqm, nos ...)?")
    ref = (parsed.supporting_instruction_ref or "").strip() or None
    if ref and kind != "client_extra":
        raise UserError("An instruction reference is only for client extra work.")
    description = (parsed.description_text or "").strip() or source_text.strip()
    if not description:
        raise UserError("Please add a short note about what happened.")

    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    typed = (parsed.section_name or "(not stated)").strip()[:120]
    section = match.matched
    wbs = resolve_wbs(conn, project_id, parsed.wbs_code, section.section_id if section else None)
    model = HindranceStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id, section_name=typed,
        section_id=section.section_id if section else None, wbs_code=wbs, hindrance_or_variation_type=kind,
        responsibility_party=party, start_time=start, end_time=end, downtime_hours=downtime_hours(start, end),
        variation_executed_qty=qty, unit=unit, supporting_instruction_ref=ref, description_text=description[:1000],
        photo_proof=photo_path, weather_log=(parsed.weather_log or "").strip()[:200] or None, timestamp=timestamp)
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
        receipt=lambda r: f"✅ Confirmed hindrance ({r['hindrance_or_variation_type'].replace('_', ' ')}, "
                          f"{r['downtime_hours']} h). Sent to the office for the hindrance register.")
