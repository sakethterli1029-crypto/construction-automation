"""Stream #4 Plant & Machinery logs: parsed text / meter photo -> PENDING -> CONFIRMED.

Meter rules are deterministic (app.engine.fuel): end_meter_reading < start_meter_reading, or a log
that starts below the asset's last confirmed end reading, raises MeterRollbackError and nothing is
staged. A meter photo may be read by OCR (CLAUDE.md allows hour-meter / odometer photos): those
digits are shown with their confidence for the sender to verify; typed digits must be in the text.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import ZERO, site_date
from app.engine.errors import MeterRollbackError
from app.engine.fuel import fuel_efficiency, meter_continuity
from app.matching.section_matcher import match_section
from app.models.stream4_machinery import MachineryLogStaging
from app.parsing.guards import ParseRejected, check_provenance, parse_meter, parse_qty, parse_site_date
from app.parsing.schemas import ParsedMachineryLog
from app.services import cards, stream_flow
from app.services.common import (
    ListReply, Outcome, Sender, UserError, load_own_staging, project_sections, section_aliases, section_name_of,
)
from app.services.stream2_material import LOW_CONFIDENCE, _best_unique

TABLE = "machinery_log_staging"
STREAM = "PM"
SCORED_FIELDS = ("start_meter_reading", "end_meter_reading", "diesel_issued_liters")


def project_assets(conn, project_id: str) -> list:
    return fetch_all(conn, """SELECT a.* FROM public.machinery_assets a
                              JOIN public.projects p ON p.entity_or_division_id = a.entity_or_division_id
                              WHERE p.project_id = %s ORDER BY a.asset_id""", (project_id,))


def resolve_asset(assets: list, parsed: ParsedMachineryLog, picked: Optional[str]) -> Optional[dict]:
    by_id = {a["asset_id"]: a for a in assets}
    if picked is not None:
        if picked not in by_id:
            raise UserError("That machine is not registered.")
        return by_id[picked]
    code = (parsed.asset_id or "").strip().upper()
    if code in by_id:
        return by_id[code]
    if parsed.asset_name:
        key = _best_unique(parsed.asset_name, {a["asset_id"]: f"{a['asset_name']} {a['asset_id']}" for a in assets})
        if key:
            return by_id[key]
    return None


def last_end_reading(conn, project_id: str, asset_id: str, exclude_staging_id: Optional[UUID] = None):
    """End reading of the asset's latest confirmed log (ledger or confirmed staging awaiting approval)."""
    row = fetch_one(conn, """
        SELECT end_meter_reading FROM public.machinery_log_staging
        WHERE project_id = %(p)s AND asset_id = %(a)s AND entry_confirmation_status = 'CONFIRMED'
          AND (%(x)s::uuid IS NULL OR staging_id <> %(x)s)
        ORDER BY log_date DESC, end_meter_reading DESC, "timestamp" DESC LIMIT 1""",
                    {"p": project_id, "a": asset_id, "x": exclude_staging_id})
    return row["end_meter_reading"] if row else None


def _efficiency(asset: dict, row: dict):
    return fuel_efficiency(asset["meter_unit"], row["start_meter_reading"], row["end_meter_reading"],
                           row["diesel_issued_liters"], asset["standard_fuel_liters_per_hour"],
                           asset["standard_km_per_liter"])


def build_card(conn, row: dict, low_fields: tuple = ()):
    asset = fetch_one(conn, "SELECT * FROM public.machinery_assets WHERE asset_id = %s", (row["asset_id"],))
    eff = _efficiency(asset, row)
    unit = asset["meter_unit"].lower()
    lines = [
        "*Machinery log: please check*",
        f"Date: {row['log_date']:%d-%b-%Y}",
        f"Machine: {asset['asset_name']} ({asset['asset_id']})",
        f"Section: {section_name_of(conn, row['project_id'], row['section_id'])}",
        f"Meter: {row['start_meter_reading']} to {row['end_meter_reading']} = {eff.meter_delta} {unit}",
        f"Diesel issued: {row['diesel_issued_liters']} L",
    ]
    if eff.fuel_liters_per_hour is not None:
        lines.append(f"Fuel: {eff.fuel_liters_per_hour} L/h (standard {asset['standard_fuel_liters_per_hour']})")
    if eff.fuel_km_per_liter is not None:
        lines.append(f"Fuel: {eff.fuel_km_per_liter} km/L (standard {asset['standard_km_per_liter']})")
    if eff.fuel_anomaly_flag:
        lines.append("⚠ Diesel use is outside the normal range for this machine.")
    if row["idle_hours"] or row["breakdown_hours"]:
        lines.append(f"Idle {row['idle_hours']} h, breakdown {row['breakdown_hours']} h")
    if low_fields:
        lines.append("⚠ Hard to read on the meter photo, please verify: " + ", ".join(low_fields))
    return cards.confirm_card(STREAM, row["staging_id"], lines)


def _low_confidence(parsed: ParsedMachineryLog) -> tuple:
    scores = {c.field: c.confidence for c in parsed.field_confidences}
    return tuple(f"{n} ({int(scores[n] * 100)}%)" if n in scores else f"{n} (unscored)"
                 for n in SCORED_FIELDS
                 if getattr(parsed, n) is not None and scores.get(n, 0.0) < LOW_CONFIDENCE)


def create_draft(conn, sender: Sender, project_id: str, parsed: ParsedMachineryLog, source_text: Optional[str],
                 from_photo: bool, timestamp: datetime, photo_path: Optional[str], staging_id: UUID,
                 event_key: str, asset_id: Optional[str] = None) -> Outcome:
    assets = project_assets(conn, project_id)
    asset = resolve_asset(assets, parsed, asset_id)
    if asset is None:
        rows = tuple((f"AST:{event_key}:{a['asset_id']}", a["asset_name"][:24], a["asset_id"]) for a in assets[:10])
        if not rows:
            raise UserError("No machinery is registered for this project yet. Please ask the office.")
        return Outcome([ListReply("Which machine is this log for?", "Pick machine", rows)], project_id)

    text = source_text or ""
    typed = {"idle_hours": parsed.idle_hours, "breakdown_hours": parsed.breakdown_hours,
             "diesel_issued_liters": parsed.diesel_issued_liters}
    if not from_photo:      # typed readings must be in the message; OCR readings are verified by the sender
        typed.update(start_meter_reading=parsed.start_meter_reading, end_meter_reading=parsed.end_meter_reading)
    check_provenance(typed, text, [asset["asset_id"], parsed.section_name or ""])

    start, end = parse_meter(parsed.start_meter_reading), parse_meter(parsed.end_meter_reading)
    if start is None or end is None:
        raise UserError("I need both the start and end meter reading. Send a clear meter photo or type them.")
    if end < start:
        raise MeterRollbackError(
            f"⛔ end_meter_reading {end} is below start_meter_reading {start}: the meter cannot run backwards. "
            "Nothing was saved. Please check the readings and send again.")
    previous = last_end_reading(conn, project_id, asset["asset_id"])
    try:
        meter_continuity(previous, start)       # a log may not start below the machine's last confirmed end reading
    except MeterRollbackError:
        raise MeterRollbackError(
            f"⛔ start_meter_reading {start} is below this machine's last confirmed end_meter_reading {previous}: "
            "the meter cannot be rolled back. Nothing was saved. Please check the readings and send again.")

    ref_day = site_date(timestamp)
    log_date = parse_site_date(parsed.log_date, ref_day, future=False) or ref_day
    if log_date > ref_day:
        raise ParseRejected("A machinery log cannot be dated in the future.")

    def hours(raw):
        value = parse_qty(raw)[0] if raw else ZERO
        if value < 0:
            raise ParseRejected("Hours cannot be negative.")
        return value
    diesel = parse_qty(parsed.diesel_issued_liters)[0] if parsed.diesel_issued_liters else ZERO

    match = match_section(parsed.section_name, project_sections(conn, project_id), section_aliases(project_id))
    typed_section = (parsed.section_name or "(not stated)").strip()[:120]
    model = MachineryLogStaging(
        staging_id=staging_id, project_id=project_id, submitted_by_user_id=sender.user_id, log_date=log_date,
        asset_id=asset["asset_id"], section_name=typed_section,
        section_id=match.matched.section_id if match.matched else None, start_meter_reading=start,
        end_meter_reading=end, meter_photo=photo_path, idle_hours=hours(parsed.idle_hours),
        breakdown_hours=hours(parsed.breakdown_hours), diesel_issued_liters=diesel, timestamp=timestamp)
    _efficiency(asset, model.model_dump())      # also fails here if the asset lacks its fuel standard
    with acting_as(conn, sender.user_id):
        insert_model(conn, model)
    if match.matched:
        low = _low_confidence(parsed) if from_photo else ()
        return Outcome([build_card(conn, load_own_staging(conn, sender, STREAM, staging_id), low)],
                       project_id, TABLE, staging_id)
    return Outcome([cards.section_list(STREAM, staging_id, typed_section, [r.section for r in match.ranked])],
                   project_id, TABLE, staging_id)


def _recheck_meter(conn, row: dict) -> None:
    """Another log may have been confirmed since the draft: re-run the continuity rule."""
    meter_continuity(last_end_reading(conn, row["project_id"], row["asset_id"], row["staging_id"]),
                     row["start_meter_reading"])


def section_options(conn, row: dict) -> list:
    return stream_flow.section_options(conn, row)


def pick_section(conn, sender: Sender, staging_id: UUID, section_id: str) -> Outcome:
    return stream_flow.pick_section(conn, sender, STREAM, staging_id, section_id, build_card)


def confirm(conn, sender: Sender, staging_id: UUID) -> Outcome:
    return stream_flow.confirm(
        conn, sender, STREAM, staging_id, validate=lambda c, r: _recheck_meter(c, r),
        receipt=lambda r: f"✅ Confirmed machinery log for {r['asset_id']} ({r['log_date']:%d-%b}). "
                          "Sent to the office for approval.")
