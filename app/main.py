"""FastAPI application.  Run: uvicorn app.main:create_app --factory"""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from app.api import approvals_routes, auth_routes, capture_routes, entry_routes, internal_routes, reports_routes, uploads_routes
from app.api.errors import register_handlers
from app.config import get_env, get_settings
from app.jobs.scheduler import JobContext, Scheduler
from app.webhook.router import router as whatsapp_router
from app.workflows.runtime import close_gate_service, get_gate_service

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"


class SecurityHeaders(BaseHTTPMiddleware):
    """Strict CSP (no inline script/style, same-origin only, photos from the Storage origin) and no caching of API data."""

    def __init__(self, app, img_origin: str = ""):
        super().__init__(app)
        img = "img-src 'self' data:" + (f" {img_origin}" if img_origin else "")
        self.csp = ("default-src 'self'; script-src 'self'; style-src 'self'; " + img +
                    "; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = self.csp
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(("/api", "/auth", "/internal")):
            response.headers["Cache-Control"] = "no-store"
        return response


def scheduler_enabled() -> bool:
    return get_env("ENABLE_SCHEDULER", "0") == "1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    if scheduler_enabled():
        gates = get_gate_service()
        task = asyncio.create_task(Scheduler(JobContext(gates._connect, gates.whatsapp, gates)).run_forever())
        log.info("in-app scheduler started")
    try:
        yield
    finally:
        if task:
            task.cancel()
        close_gate_service()


def create_app() -> FastAPI:
    app = FastAPI(title="Construction Operations Engine", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    storage_origin = get_settings().supabase_url
    app.add_middleware(SecurityHeaders, img_origin=storage_origin)
    register_handlers(app)
    app.include_router(whatsapp_router)
    for module in (auth_routes, approvals_routes, capture_routes, reports_routes, entry_routes, uploads_routes, internal_routes):
        app.include_router(module.router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    if STATIC_DIR.is_dir() and any(STATIC_DIR.iterdir()):
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="dashboard")
    return app
