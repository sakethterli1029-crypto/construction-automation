"""WhatsApp message builders. Formatting only: every number arrives computed."""
from typing import Sequence
from uuid import UUID

from app.services.common import ButtonsReply, ListReply

LIST_PAGE = 9  # WhatsApp lists hold 10 rows; the 10th is "More..."


def confirm_card(stream: str, staging_id: UUID, lines: Sequence[str], can_confirm: bool = True) -> ButtonsReply:
    buttons = [(f"CNF:{stream}:{staging_id}", "Confirm")] if can_confirm else []
    buttons.append((f"EDT:{stream}:{staging_id}", "Edit"))
    return ButtonsReply("\n".join(lines), tuple(buttons))


def section_list(stream: str, staging_id: UUID, typed: str, sections: Sequence, offset: int = 0,
                 note: str = "") -> ListReply:
    """`sections` is ordered best match first."""
    page = sections[offset:offset + LIST_PAGE]
    rows = [(f"SEC:{stream}:{staging_id}:{s.section_id}", s.section_name, s.section_name) for s in page]
    if len(sections) > LIST_PAGE:
        next_offset = offset + LIST_PAGE if offset + LIST_PAGE < len(sections) else 0
        rows.append((f"MORE:{stream}:{staging_id}:{next_offset}", "More sections", "Show the next sections"))
    body = (note + "\n" if note else "") + f"Which section did you mean by \"{typed[:80]}\"?"
    return ListReply(body, "Pick section", tuple(rows))
