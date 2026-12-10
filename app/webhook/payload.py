"""Flatten Meta's webhook envelope into InboundMessage records.

Only text, image (camera photo) and interactive replies are processed. Delivery
`statuses` callbacks carry no messages and are therefore ignored.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

SUPPORTED_TYPES = ("text", "image", "interactive")


@dataclass(frozen=True)
class InboundMessage:
    message_id: str
    phone: str                      # E.164 with '+'
    type: str
    timestamp: datetime
    raw: dict
    text: Optional[str] = None      # text body or image caption
    media_id: Optional[str] = None
    reply_id: Optional[str] = None  # interactive button / list row id


def _message(m: dict) -> Optional[InboundMessage]:
    message_id, sender = m.get("id"), m.get("from")
    if not message_id or not sender or len(message_id) > 128:
        return None
    kind = str(m.get("type", "unknown"))[:20]
    try:
        timestamp = datetime.fromtimestamp(int(m["timestamp"]), tz=timezone.utc)
    except (KeyError, ValueError, OverflowError, OSError):
        timestamp = datetime.now(timezone.utc)
    text = media_id = reply_id = None
    if kind == "text":
        text = (m.get("text") or {}).get("body")
    elif kind == "image":
        image = m.get("image") or {}
        media_id, text = image.get("id"), image.get("caption")
    elif kind == "interactive":
        interactive = m.get("interactive") or {}
        reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
        reply_id = reply.get("id")
    digits = "".join(c for c in str(sender) if c.isdigit())
    return InboundMessage(message_id, f"+{digits}"[:20], kind, timestamp, m, text, media_id, reply_id)


def extract_messages(body: dict) -> List[InboundMessage]:
    found = []
    if not isinstance(body, dict):
        return found
    for entry in body.get("entry") or []:
        for change in entry.get("changes") or []:
            for m in (change.get("value") or {}).get("messages") or []:
                parsed = _message(m)
                if parsed:
                    found.append(parsed)
    return found
