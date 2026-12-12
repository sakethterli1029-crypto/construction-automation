"""FastAPI endpoints for the WhatsApp Business Cloud API webhook."""
import hmac
import json
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse

from app.config import get_settings
from app.db import connect
from app.integrations.gemini_parser import GeminiParser
from app.integrations.storage import SupabaseStorage
from app.integrations.whatsapp_client import HttpWhatsAppClient
from app.webhook.dispatcher import Services, handle_message
from app.webhook.payload import extract_messages
from app.webhook.security import verify_signature
from app.workflows.runtime import get_gate_service

router = APIRouter()
PATH = "/webhook/whatsapp"


@lru_cache(maxsize=1)
def get_services() -> Services:
    s = get_settings()
    return Services(
        settings=s,
        connect=connect,
        whatsapp=HttpWhatsAppClient(s.whatsapp_system_user_token, s.whatsapp_phone_number_id,
                                    s.whatsapp_graph_api_version),
        storage=SupabaseStorage(s.supabase_url, s.supabase_service_role_key, s.supabase_media_bucket),
        parser=GeminiParser(s.gemini_api_key, s.gemini_model, s.gemini_fallback_model),
        gates=get_gate_service(),
    )


@router.get(PATH)
def verify_webhook(request: Request, services: Services = Depends(get_services)):
    """Meta's subscription challenge."""
    params = request.query_params
    expected = services.settings.whatsapp_verify_token
    token = params.get("hub.verify_token", "")
    if (params.get("hub.mode") == "subscribe" and expected
            and hmac.compare_digest(token.encode(), expected.encode())):
        return PlainTextResponse(params.get("hub.challenge", ""))
    raise HTTPException(status_code=403, detail="verification failed")


@router.post(PATH)
async def receive_webhook(request: Request, services: Services = Depends(get_services)):
    raw = await request.body()
    secret = services.settings.meta_app_secret
    if not secret:  # fail closed: nothing is processed unverified
        raise HTTPException(status_code=503, detail="webhook is not configured")
    header = request.headers.get("x-hub-signature-256")
    if not header:
        raise HTTPException(status_code=401, detail="missing signature")
    if not verify_signature(raw, header, secret):
        raise HTTPException(status_code=403, detail="invalid signature")
    try:
        body = json.loads(raw)
    except ValueError:
        return {"status": "ignored"}
    results = [await run_in_threadpool(handle_message, services, m) for m in extract_messages(body)]
    return {"status": "ok", "results": results}
