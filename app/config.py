"""Runtime configuration loaded exclusively from .env (CLAUDE.md Security Lock #2)."""
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)


def get_database_url(required: bool = True) -> Optional[str]:
    """Raw libpq-style URL (postgresql://...) for psycopg."""
    url = os.getenv("DATABASE_URL", "").strip()
    if not url and required:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    return url or None


def get_sqlalchemy_url() -> str:
    """Same URL, rewritten for SQLAlchemy's psycopg (v3) dialect."""
    url = get_database_url()
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def get_app_env() -> str:
    return os.getenv("APP_ENV", "").strip().lower()


# ---------------------------------------------------------------------------
# Slice 3: WhatsApp, Gemini and private Storage
# ---------------------------------------------------------------------------
def get_env(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


@dataclass(frozen=True)
class Settings:
    meta_app_secret: str
    whatsapp_verify_token: str
    whatsapp_system_user_token: str
    whatsapp_phone_number_id: str
    whatsapp_graph_api_version: str
    gemini_api_key: str
    gemini_model: str
    supabase_url: str
    supabase_service_role_key: str
    supabase_media_bucket: str
    signed_url_ttl_seconds: int
    gemini_fallback_model: str = "gemini-3.5-flash-lite"
    supabase_anon_key: str = ""
    supabase_jwt_secret: str = ""        # legacy HS256 projects only; newer projects verify through the JWKS
    job_runner_token: str = ""
    supabase_jwks_json: str = ""         # optional pinned copy of {SUPABASE_URL}/auth/v1/.well-known/jwks.json


def get_settings() -> Settings:
    return Settings(
        meta_app_secret=get_env("META_APP_SECRET"),
        whatsapp_verify_token=get_env("WHATSAPP_VERIFY_TOKEN"),
        whatsapp_system_user_token=get_env("WHATSAPP_SYSTEM_USER_TOKEN"),
        whatsapp_phone_number_id=get_env("WHATSAPP_PHONE_NUMBER_ID"),
        whatsapp_graph_api_version=get_env("WHATSAPP_GRAPH_API_VERSION", "v21.0"),
        gemini_api_key=get_env("GEMINI_API_KEY"),
        gemini_model=get_env("GEMINI_MODEL", "gemini-4-hydrogen"),
        gemini_fallback_model=get_env("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite"),
        supabase_url=get_env("SUPABASE_URL").rstrip("/"),
        supabase_service_role_key=get_env("SUPABASE_SERVICE_ROLE_KEY"),
        supabase_media_bucket=get_env("SUPABASE_MEDIA_BUCKET", "site-media"),
        signed_url_ttl_seconds=int(get_env("SIGNED_URL_TTL_SECONDS", "300")),
        supabase_anon_key=get_env("SUPABASE_ANON_KEY"),
        supabase_jwt_secret=get_env("SUPABASE_JWT_SECRET"),
        job_runner_token=get_env("JOB_RUNNER_TOKEN"),
        supabase_jwks_json=get_env("SUPABASE_JWKS_JSON"),
    )
