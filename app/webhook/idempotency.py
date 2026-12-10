"""PostgreSQL idempotency on Meta's message id.

claim_event: the primary key lets exactly one delivery win, also under
concurrency. finish_event runs in the SAME transaction as the staging writes, so
a crash leaves neither; a PROCESSING claim older than 5 minutes can be retaken.
"""
from datetime import datetime
from typing import Optional

from psycopg.types.json import Jsonb

from app.services.common import Outcome, Sender
from app.webhook.payload import InboundMessage


class ClaimLost(RuntimeError):
    """Another worker retook this event; roll back our writes."""


def claim_event(conn, msg: InboundMessage, sender: Optional[Sender]) -> Optional[datetime]:
    """Returns the claim time, or None when this message is a duplicate."""
    row = conn.execute("""
        INSERT INTO public.whatsapp_webhook_events
          (message_id, sender_phone_e164, sender_user_id, message_type, raw_message, claimed_at)
        VALUES (%s, %s, %s, %s, %s, clock_timestamp())
        ON CONFLICT (message_id) DO UPDATE SET claimed_at = clock_timestamp()
          WHERE whatsapp_webhook_events.processing_status = 'PROCESSING'
            AND whatsapp_webhook_events.claimed_at < clock_timestamp() - interval '5 minutes'
        RETURNING claimed_at""",
        (msg.message_id, msg.phone, sender.user_id if sender else None, msg.type,
         # unknown senders' content is not retained
         Jsonb(msg.raw if sender else {}))).fetchone()
    return row[0] if row else None


def finish_event(conn, message_id: str, claimed_at: datetime, status: str, outcome: Optional[Outcome] = None,
                 media_path: Optional[str] = None, parsed_draft: Optional[dict] = None,
                 error_detail: Optional[str] = None) -> None:
    outcome = outcome or Outcome()
    updated = conn.execute("""
        UPDATE public.whatsapp_webhook_events SET
          processing_status = %s, project_id = %s, staging_table = %s, staging_id = %s,
          media_storage_path = %s, parsed_draft = %s, error_detail = %s, processed_at = clock_timestamp()
        WHERE message_id = %s AND processing_status = 'PROCESSING' AND claimed_at = %s""",
        (status, outcome.project_id, outcome.staging_table, outcome.staging_id, media_path,
         Jsonb(parsed_draft) if parsed_draft is not None else None,
         error_detail or outcome.error_detail, message_id, claimed_at))
    if updated.rowcount != 1:
        raise ClaimLost(message_id)
