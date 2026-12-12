"""Process-wide GateService for the web app (built lazily on first use, closed on shutdown)."""
from functools import lru_cache

from app.config import get_settings
from app.db import connect
from app.integrations.whatsapp_client import HttpWhatsAppClient
from app.workflows.checkpointer import open_checkpointer
from app.workflows.gates import GateService


@lru_cache(maxsize=1)
def get_gate_service() -> GateService:
    s = get_settings()
    whatsapp = HttpWhatsAppClient(s.whatsapp_system_user_token, s.whatsapp_phone_number_id,
                                  s.whatsapp_graph_api_version)
    return GateService(connect, whatsapp, open_checkpointer)


def close_gate_service() -> None:
    if get_gate_service.cache_info().currsize:
        get_gate_service().close()
        get_gate_service.cache_clear()
