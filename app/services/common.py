"""Shared types and queries for the Slice 3 services."""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from uuid import UUID, uuid5, NAMESPACE_URL

from app.db import fetch_all, fetch_one
from app.matching.section_matcher import Section
from app.parsing.prompts import load_glossary


class UserError(Exception):
    """A problem to explain to the sender; nothing is written."""


@dataclass(frozen=True)
class Sender:
    user_id: UUID
    full_name: str
    role: str
    phone: str
    project_ids: Tuple[str, ...]


@dataclass(frozen=True)
class TextReply:
    body: str


@dataclass(frozen=True)
class ButtonsReply:
    body: str
    buttons: Tuple[Tuple[str, str], ...]


@dataclass(frozen=True)
class ListReply:
    body: str
    button_label: str
    rows: Tuple[Tuple[str, str, str], ...]


@dataclass
class Outcome:
    replies: List[object] = field(default_factory=list)
    project_id: Optional[str] = None
    staging_table: Optional[str] = None
    staging_id: Optional[UUID] = None
    error_detail: Optional[str] = None


# Stream code -> PENDING staging table. Every WhatsApp button id is validated against this registry.
STAGING_TABLES = {
    "WD": "work_done_staging", "MI": "material_issue_staging", "IN": "material_inward_staging",
    "AT": "attendance_staging", "PM": "machinery_log_staging", "SI": "site_indent_staging",
    "HV": "hindrance_staging", "QC": "qa_qc_staging",
}


def staging_id_for(message_id: str) -> UUID:
    """Same WhatsApp message -> same staging_id, a second idempotency guard."""
    return uuid5(NAMESPACE_URL, f"whatsapp:{message_id}")


def load_own_staging(conn, sender: Sender, stream: str, staging_id: UUID, for_update: bool = False) -> dict:
    """A staging row may only be acted on by the person who submitted it."""
    table = STAGING_TABLES[stream]
    row = fetch_one(conn, f"SELECT * FROM public.{table} WHERE staging_id = %s"
                          + (" FOR UPDATE" if for_update else ""), (staging_id,))
    if row is None or row["submitted_by_user_id"] != sender.user_id or row["project_id"] not in sender.project_ids:
        raise UserError("I could not find that entry among your submissions.")
    return row


def require_pending(row: dict) -> None:
    status = row["entry_confirmation_status"]
    if status != "PENDING":
        raise UserError(f"This entry is already {status}. Nothing changed.")


def reject_entry(conn, sender: Sender, stream: str, staging_id: UUID) -> Outcome:
    """[Edit]: discard the draft; the sender re-sends a corrected message."""
    with conn.transaction():
        row = load_own_staging(conn, sender, stream, staging_id, for_update=True)
        require_pending(row)
        conn.execute(f"UPDATE public.{STAGING_TABLES[stream]} SET entry_confirmation_status = 'REJECTED' "
                     "WHERE staging_id = %s", (staging_id,))
    return Outcome([TextReply("Discarded. Please send the corrected message.")], row["project_id"],
                   STAGING_TABLES[stream], staging_id)


def project_sections(conn, project_id: str, boq_item_code: Optional[str] = None) -> List[Section]:
    """Sections that carry work (have BOQ allocations), optionally for one item."""
    rows = fetch_all(conn, """
        SELECT s.section_id, s.section_name FROM public.custom_sections s
        WHERE s.project_id = %(p)s AND EXISTS (
          SELECT 1 FROM public.section_boq_allocations a
          WHERE a.project_id = s.project_id AND a.section_id = s.section_id
            AND (%(b)s::text IS NULL OR a.boq_item_code = %(b)s))
        ORDER BY s.section_id""", {"p": project_id, "b": boq_item_code})
    return [Section(r["section_id"], r["section_name"]) for r in rows]


def section_aliases(project_id: str) -> dict:
    return load_glossary()["section_aliases"].get(project_id, {})


def section_name_of(conn, project_id: str, section_id: str) -> str:
    row = fetch_one(conn, "SELECT section_name FROM public.custom_sections WHERE project_id = %s AND section_id = %s",
                    (project_id, section_id))
    return row["section_name"]


def single_wbs_code(conn, project_id: str, section_id: str, boq_item_code: Optional[str]) -> Optional[str]:
    """wbs_code is filled only when exactly one activity fits; never guessed."""
    if boq_item_code is None:
        return None
    rows = fetch_all(conn, """SELECT wbs_code FROM public.wbs_activities
                              WHERE project_id = %s AND section_id = %s AND boq_item_code = %s""",
                     (project_id, section_id, boq_item_code))
    return rows[0]["wbs_code"] if len(rows) == 1 else None


def resolve_wbs(conn, project_id: str, wbs_code: Optional[str], section_id: Optional[str]) -> Optional[str]:
    """A typed wbs_code must exist in the project (and belong to the section when it is known)."""
    code = (wbs_code or "").strip().upper()
    if not code:
        return None
    row = fetch_one(conn, "SELECT section_id FROM public.wbs_activities WHERE project_id = %s AND wbs_code = %s",
                    (project_id, code))
    if row is None:
        raise UserError(f"WBS code {code} was not found in this project.")
    if section_id is not None and row["section_id"] != section_id:
        raise UserError(f"WBS code {code} belongs to a different section.")
    return code
