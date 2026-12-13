"""WhatsApp Business Cloud API: media download and text / button / list replies."""
import logging
from typing import Protocol, Sequence, Tuple

import httpx

log = logging.getLogger(__name__)

Button = Tuple[str, str]          # (reply id, title <= 20 chars)
Row = Tuple[str, str, str]        # (reply id, title <= 24 chars, description <= 72 chars)


class WhatsAppClient(Protocol):
    def get_media(self, media_id: str) -> Tuple[bytes, str]: ...
    def send_text(self, to: str, body: str) -> None: ...
    def send_buttons(self, to: str, body: str, buttons: Sequence[Button]) -> None: ...
    def send_list(self, to: str, body: str, button_label: str, rows: Sequence[Row]) -> None: ...


class HttpWhatsAppClient:
    def __init__(self, token: str, phone_number_id: str, api_version: str):
        self._phone_number_id = phone_number_id
        self._base = f"https://graph.facebook.com/{api_version}"
        self._headers = {"Authorization": f"Bearer {token}"}

    def get_media(self, media_id: str) -> Tuple[bytes, str]:
        with httpx.Client(headers=self._headers, timeout=30) as client:
            meta = client.get(f"{self._base}/{media_id}")
            meta.raise_for_status()
            info = meta.json()
            blob = client.get(info["url"])
            blob.raise_for_status()
            return blob.content, info.get("mime_type", "image/jpeg")

    def _send(self, to: str, payload: dict) -> None:
        body = {"messaging_product": "whatsapp", "to": to.lstrip("+"), **payload}
        # Short on purpose: approval notices go out one by one inside the job / API request that opens a gate, so an
        # unreachable Meta endpoint must not hold that request for 30 s per approver (the notice is retried later).
        resp = httpx.post(f"{self._base}/{self._phone_number_id}/messages", headers=self._headers,
                          json=body, timeout=httpx.Timeout(10.0, connect=5.0))
        if resp.is_error:  # Meta explains the failure only in the body
            log.error("WhatsApp send failed: HTTP %s %s", resp.status_code, resp.text)
        resp.raise_for_status()

    def send_text(self, to: str, body: str) -> None:
        self._send(to, {"type": "text", "text": {"body": body[:4096]}})

    def send_buttons(self, to: str, body: str, buttons: Sequence[Button]) -> None:
        self._send(to, {"type": "interactive", "interactive": {
            "type": "button",
            "body": {"text": body[:1024]},
            "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": t[:20]}} for i, t in buttons]},
        }})

    def send_list(self, to: str, body: str, button_label: str, rows: Sequence[Row]) -> None:
        self._send(to, {"type": "interactive", "interactive": {
            "type": "list",
            "body": {"text": body[:1024]},
            "action": {"button": button_label[:20], "sections": [{"rows": [
                {"id": i, "title": t[:24], "description": d[:72]} for i, t, d in rows[:10]
            ]}]},
        }})
