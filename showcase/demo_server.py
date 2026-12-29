"""Run the REAL dashboard (app.main.create_app) against TEST_DATABASE_URL for the recording.

Only the outside world is stubbed: Supabase Auth (a fixed demo login that mints an HS256 token the app verifies
normally), WhatsApp (nothing is sent) and Storage. Everything else - routes, RLS, LangGraph interrupt() +
PostgresSaver gates, the QA/QC lock - is the production code.

    python showcase/demo_server.py          # http://127.0.0.1:8765  (director@demo.example / demo-password)
"""
import _testdb  # noqa: F401  (must be first)

import os
import time

import jwt

DEMO_SECRET = "showcase-demo-hs256-secret-" + "x" * 24
os.environ["SUPABASE_JWT_SECRET"] = DEMO_SECRET
os.environ["SUPABASE_URL"] = ""            # no issuer pinning for the demo token; nothing talks to Supabase
os.environ["ENABLE_SCHEDULER"] = "0"

import uvicorn  # noqa: E402

from app.api.deps import ApiContext, get_context  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import connect  # noqa: E402
from app.integrations.gotrue import AuthRejected  # noqa: E402
from app.main import create_app  # noqa: E402
from app.workflows.checkpointer import open_checkpointer  # noqa: E402
from app.workflows.gates import GateService  # noqa: E402
from scripts.generate_fake_project import USER_IDS  # noqa: E402

EMAIL, PASSWORD, USER = "director@demo.example", "demo-password", "DIR-01"
PORT = 8765


class NoWhatsApp:
    """Nothing is ever sent to Meta from the showcase."""
    def get_media(self, media_id): raise NotImplementedError
    def send_text(self, to, body): pass
    def send_buttons(self, to, body, buttons): pass
    def send_list(self, to, body, button_label, rows): pass


class NoStorage:
    def upload_private(self, object_path, data, content_type): raise NotImplementedError
    def signed_url(self, storage_path, expires_in): return ""


class DemoAuth:
    def _tokens(self):
        claims = {"sub": str(USER_IDS[USER]), "aud": "authenticated", "role": "authenticated",
                  "exp": int(time.time()) + 3600}
        return {"access_token": jwt.encode(claims, DEMO_SECRET, algorithm="HS256"), "refresh_token": "demo-refresh",
                "expires_in": 3600, "token_type": "bearer"}

    def password_login(self, email, password):
        if (email, password) != (EMAIL, PASSWORD):
            raise AuthRejected("bad credentials")
        return self._tokens()

    def refresh(self, refresh_token):
        if refresh_token != "demo-refresh":
            raise AuthRejected("bad")
        return self._tokens()


def build_app():
    gates = GateService(connect, NoWhatsApp(), open_checkpointer)
    ctx = ApiContext(get_settings(), connect, gates, NoStorage(), DemoAuth())
    app = create_app()
    app.dependency_overrides[get_context] = lambda: ctx
    return app


if __name__ == "__main__":
    uvicorn.run(build_app(), host="127.0.0.1", port=PORT, log_level="warning")
