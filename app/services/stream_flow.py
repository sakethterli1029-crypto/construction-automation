"""Generic section-pick and confirm steps shared by Streams #3-#6.

Section matching follows CLAUDE.md workflow rule #1: >= 85% and unambiguous auto-maps,
anything else becomes a WhatsApp Interactive List (cards.section_list).
"""
from typing import Callable, Optional
from uuid import UUID

from app.matching.section_matcher import match_section
from app.services.common import (
    STAGING_TABLES, Outcome, Sender, TextReply, UserError, load_own_staging, project_sections, require_pending,
    resolve_wbs, section_aliases,
)


def section_options(conn, row: dict) -> list:
    """Every project section that carries work, best match for the typed name first."""
    match = match_section(row["section_name"], project_sections(conn, row["project_id"]),
                          section_aliases(row["project_id"]))
    return [r.section for r in match.ranked]


def pick_section(conn, sender: Sender, stream: str, staging_id: UUID, section_id: str,
                 build_card: Callable[[object, dict], object]) -> Outcome:
    """[Pick section] tap: store the chosen section and show the confirm card."""
    table = STAGING_TABLES[stream]
    with conn.transaction():
        row = load_own_staging(conn, sender, stream, staging_id, for_update=True)
        require_pending(row)
        if section_id not in {s.section_id for s in project_sections(conn, row["project_id"])}:
            raise UserError("That section is not part of this project.")
        if "wbs_code" in row:
            resolve_wbs(conn, row["project_id"], row["wbs_code"], section_id)
        conn.execute(f"UPDATE public.{table} SET section_id = %s WHERE staging_id = %s", (section_id, staging_id))
        reply = build_card(conn, {**row, "section_id": section_id})
    return Outcome([reply], row["project_id"], table, staging_id)


def confirm(conn, sender: Sender, stream: str, staging_id: UUID, receipt: Callable[[dict], str],
            validate: Optional[Callable[[object, dict], None]] = None,
            after_confirm: Optional[Callable[[object, dict], None]] = None,
            needs_section: bool = True) -> Outcome:
    """[Confirm] tap: PENDING -> CONFIRMED by the person who submitted it (1-tap site-engineer confirm).
    `validate` re-checks business rules inside the transaction; it raises to refuse the confirmation."""
    table = STAGING_TABLES[stream]
    with conn.transaction():
        row = load_own_staging(conn, sender, stream, staging_id, for_update=True)
        require_pending(row)
        if needs_section and row["section_id"] is None:
            raise UserError("Please pick the section from the list first.")
        if validate is not None:
            validate(conn, row)
        conn.execute(f"UPDATE public.{table} SET entry_confirmation_status = 'CONFIRMED' WHERE staging_id = %s",
                     (staging_id,))
        if after_confirm is not None:
            after_confirm(conn, row)
    return Outcome([TextReply(receipt(row))], row["project_id"], table, staging_id)
