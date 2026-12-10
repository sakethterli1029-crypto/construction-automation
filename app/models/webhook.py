"""Slice 3 system log: one row per WhatsApp message id (the idempotency key)."""
from datetime import datetime
from typing import Any, Dict, Literal, Optional
from uuid import UUID

from pydantic import Field

from app.models.common import Code, TableModel

ProcessingStatus = Literal["PROCESSING", "PROCESSED", "IGNORED_SENDER", "UNSUPPORTED", "FAILED"]


class WhatsappWebhookEvent(TableModel):
    TABLE = "whatsapp_webhook_events"
    message_id: str = Field(min_length=1, max_length=128)
    sender_phone_e164: str = Field(min_length=1, max_length=20)  # unvalidated: unknown senders are logged too
    sender_user_id: Optional[UUID] = None
    project_id: Optional[Code] = None
    message_type: str = Field(min_length=1, max_length=20)
    raw_message: Dict[str, Any]
    media_storage_path: Optional[str] = None
    parsed_draft: Optional[Dict[str, Any]] = None
    processing_status: ProcessingStatus = "PROCESSING"
    staging_table: Optional[str] = Field(default=None, max_length=40)
    staging_id: Optional[UUID] = None
    error_detail: Optional[str] = None
    claimed_at: Optional[datetime] = None
    processed_at: Optional[datetime] = None
