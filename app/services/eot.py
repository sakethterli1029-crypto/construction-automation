"""Extension of Time dossier: total_excused_delay_days (CLIENT / WEATHER hindrances only), affected WBS,
a timestamped evidence bundle (private photos as short-lived signed URLs) and the VO register."""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from app.db import fetch_all
from app.engine.decimal_utils import IST
from app.engine.eot import DEFAULT_WORKING_HOURS_PER_DAY, excused_delay
from app.integrations.storage import MediaStorage
from app.services.ledger_rows import rows
from app.services.media import signed_media_url


def build_eot_dossier(conn, storage: Optional[MediaStorage], viewer_user_id: UUID, project_id: str,
                      period_start: date, period_end: date,
                      working_hours_per_day: Decimal = DEFAULT_WORKING_HOURS_PER_DAY,
                      url_expires_in: int = 900) -> dict:
    window = ("(start_time AT TIME ZONE 'Asia/Kolkata')::date BETWEEN %s AND %s", (period_start, period_end))
    hindrances = rows(conn, "hindrance_log", project_id, *window)
    result = excused_delay(hindrances, working_hours_per_day)
    excused = {e.hindrance_id for e in result.entries}
    evidence = []
    for h in sorted(hindrances, key=lambda r: (r.start_time, str(r.hindrance_id))):
        if h.hindrance_id not in excused:
            continue
        link = None
        if h.photo_proof and storage is not None:
            link = signed_media_url(conn, storage, viewer_user_id, "HV", h.staging_id, url_expires_in)
        evidence.append({
            "hindrance_id": str(h.hindrance_id), "section_id": h.section_id, "wbs_code": h.wbs_code,
            "hindrance_or_variation_type": h.hindrance_or_variation_type,
            "responsibility_party": h.responsibility_party,
            "start_time": h.start_time.astimezone(IST).isoformat(), "end_time": h.end_time.astimezone(IST).isoformat(),
            "downtime_hours": h.downtime_hours, "description_text": h.description_text,
            "weather_log": h.weather_log, "gps_coords": h.gps_coords, "photo_signed_url": link,
            "recorded_at": h.timestamp.astimezone(IST).isoformat()})
    vos = fetch_all(conn, """SELECT v.variation_order_id, v.hindrance_id, v.section_id,
                                    v.unbilled_extra_item_description, v.executed_qty, v.unit,
                                    v.supporting_instruction_ref, v.variation_order_signed_rate
                             FROM public.variation_orders v
                             JOIN public.hindrance_log h ON h.hindrance_id = v.hindrance_id
                             WHERE v.project_id = %s AND (h.start_time AT TIME ZONE 'Asia/Kolkata')::date
                                   BETWEEN %s AND %s ORDER BY h.start_time""", (project_id, period_start, period_end))
    return {
        "project_id": project_id, "period_start": period_start, "period_end": period_end,
        "total_excused_delay_days": result.total_excused_delay_days,
        "total_excused_hours": result.total_excused_hours, "affected_wbs": list(result.affected_wbs),
        "excluded_hindrance_ids": [str(i) for i in result.excluded_hindrance_ids],
        "timestamped_evidence_bundle": evidence, "variation_order_register": vos,
    }
