"""FastAPI application.  Run: uvicorn app.main:create_app --factory"""
from fastapi import FastAPI

from app.webhook.router import router as whatsapp_router


def create_app() -> FastAPI:
    app = FastAPI(title="Construction Operations Engine", docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(whatsapp_router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app
