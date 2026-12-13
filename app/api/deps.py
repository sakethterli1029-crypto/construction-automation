"""Request-scoped dependencies: shared context, Supabase JWT verification and the acting user."""
import json
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Callable, Iterator, Optional
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, Request

from app.config import Settings, get_settings
from app.db import connect
from app.engine.errors import ApprovalNotAuthorizedError
from app.integrations.gotrue import AuthClient, GoTrueClient
from app.integrations.storage import MediaStorage, SupabaseStorage
from app.services.actors import MASTER_EDITOR_ROLES, OFFICE_ROLES, Actor, load_actor
from app.workflows.gates import GateService
from app.workflows.runtime import get_gate_service


@dataclass
class ApiContext:
    settings: Settings
    connect: Callable
    gates: GateService
    storage: MediaStorage
    auth: AuthClient


@lru_cache(maxsize=1)
def get_context() -> ApiContext:
    s = get_settings()
    return ApiContext(s, connect, get_gate_service(), SupabaseStorage(s.supabase_url, s.supabase_service_role_key,
                                                                      s.supabase_media_bucket),
                      GoTrueClient(s.supabase_url, s.supabase_anon_key))


def db(ctx: ApiContext = Depends(get_context)) -> Iterator:
    with ctx.connect() as conn:
        yield conn


async def json_body(request: Request) -> dict:
    """JSON object body with numbers kept as Decimal (the models reject binary floats)."""
    raw = await request.body()
    try:
        body = json.loads(raw or b"{}", parse_float=Decimal)
    except ValueError:
        raise HTTPException(422, "request body is not valid JSON")
    if not isinstance(body, dict):
        raise HTTPException(422, "request body must be a JSON object")
    return body


# ---------------------------------------------------------------------------
# Supabase JWT
# ---------------------------------------------------------------------------
@lru_cache(maxsize=4)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json", cache_keys=True, lifespan=3600)


def verify_token(token: str, settings: Settings) -> UUID:
    """Signature, expiry, audience and issuer are all checked; the token's `sub` is the user_roles.user_id."""
    try:
        alg = jwt.get_unverified_header(token).get("alg", "")
        if alg == "HS256":
            if not settings.supabase_jwt_secret:
                raise jwt.InvalidTokenError("HS256 tokens are not accepted by this deployment")
            key = settings.supabase_jwt_secret
        elif alg in ("ES256", "RS256", "EdDSA"):
            if not settings.supabase_url:
                raise jwt.InvalidTokenError("no JWKS configured")
            key = _jwks_client(settings.supabase_url).get_signing_key_from_jwt(token).key
        else:
            raise jwt.InvalidTokenError("unsupported algorithm")
        options = {"require": ["exp", "sub"]}
        claims = jwt.decode(token, key, algorithms=[alg], audience="authenticated", options=options,
                            issuer=f"{settings.supabase_url}/auth/v1" if settings.supabase_url else None)
        return UUID(str(claims["sub"]))
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "invalid or expired token", headers={"WWW-Authenticate": "Bearer"})


def current_actor(authorization: Optional[str] = Header(default=None), ctx: ApiContext = Depends(get_context),
                  conn=Depends(db)) -> Actor:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    user_id = verify_token(authorization[7:].strip(), ctx.settings)
    try:
        return load_actor(conn, user_id)
    except ApprovalNotAuthorizedError:
        raise HTTPException(403, "this account is not an active user of the system")


def office_actor(actor: Actor = Depends(current_actor)) -> Actor:
    """Billing Engineer, Admin or Director. Field roles never use the dashboard API."""
    actor.require_role(OFFICE_ROLES, "the dashboard")
    return actor


def master_actor(actor: Actor = Depends(office_actor)) -> Actor:
    actor.require_role(MASTER_EDITOR_ROLES, "editing master data")
    return actor


def director_actor(actor: Actor = Depends(office_actor)) -> Actor:
    actor.require_role(("DIRECTOR",), "this action")
    return actor


def project_actor(project_id: str, actor: Actor = Depends(office_actor)) -> Actor:
    actor.require_member(project_id)
    return actor
