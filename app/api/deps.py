"""Request-scoped dependencies: shared context, Supabase JWT verification and the acting user."""
import json
import logging
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Callable, Dict, Iterator, Optional
from uuid import UUID

import httpx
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

log = logging.getLogger(__name__)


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
IAT_SKEW_SECONDS = 300           # tolerated clock difference between Supabase and this server
JWKS_TTL_SECONDS = 3600
JWKS_RETRY_SECONDS = 30            # an unknown key id may mean a key rotation: refetch, but not on every request
_jwks_lock = threading.Lock()
_jwks_cache: Dict[str, dict] = {}


class KeyServerUnavailable(Exception):
    """The signing keys could not be loaded (network problem), which is not the caller's fault."""


def _fetch_jwks(url: str) -> dict:
    """Fetched with httpx (the same client /auth/login uses), not urllib, which some networks reset on TLS."""
    try:
        resp = httpx.get(f"{url}/auth/v1/.well-known/jwks.json", timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise KeyServerUnavailable(f"could not load the JWKS: {type(exc).__name__}") from exc
    if not isinstance(data, dict) or not data.get("keys"):
        raise KeyServerUnavailable("the JWKS response has no keys")
    return data


def _jwks(settings: Settings, kid: Optional[str], now: Optional[float] = None) -> jwt.PyJWKSet:
    """Key set for verification: SUPABASE_JWKS_JSON from .env if set (no network), else a cached httpx fetch that is
    refreshed hourly and once more (rate limited) when a token names a key id we do not have."""
    if settings.supabase_jwks_json:
        try:
            return jwt.PyJWKSet.from_dict(json.loads(settings.supabase_jwks_json))
        except (ValueError, jwt.PyJWTError) as exc:
            raise jwt.InvalidTokenError("SUPABASE_JWKS_JSON is not a valid key set") from exc
    now = time.monotonic() if now is None else now
    with _jwks_lock:
        entry = _jwks_cache.get(settings.supabase_url)
        stale = entry is None or now - entry["at"] > JWKS_TTL_SECONDS
        unknown = (entry is not None and kid is not None and kid not in entry["kids"]
                   and now - entry["at"] > JWKS_RETRY_SECONDS)
        if stale or unknown:
            data = _fetch_jwks(settings.supabase_url)
            keyset = jwt.PyJWKSet.from_dict(data)
            entry = {"at": now, "set": keyset, "kids": {k.key_id for k in keyset.keys}}
            _jwks_cache[settings.supabase_url] = entry
        return entry["set"]


def _signing_key(token: str, settings: Settings):
    kid = jwt.get_unverified_header(token).get("kid")
    keyset = _jwks(settings, kid)
    keys = keyset.keys
    if kid is not None:
        for k in keys:
            if k.key_id == kid:
                return k.key
        raise jwt.InvalidTokenError("unknown signing key")
    if len(keys) == 1:
        return keys[0].key
    raise jwt.InvalidTokenError("token has no key id")


def verify_token(token: str, settings: Settings) -> UUID:
    """Signature, expiry, audience and issuer are all checked; the token's `sub` is the user_roles.user_id."""
    try:
        alg = jwt.get_unverified_header(token).get("alg", "")
        if alg == "HS256":
            if not settings.supabase_jwt_secret:
                raise jwt.InvalidTokenError("HS256 tokens are not accepted by this deployment")
            key = settings.supabase_jwt_secret
        elif alg in ("ES256", "RS256", "EdDSA"):
            if not settings.supabase_url and not settings.supabase_jwks_json:
                raise jwt.InvalidTokenError("no JWKS configured")
            key = _signing_key(token, settings)
        else:
            raise jwt.InvalidTokenError("unsupported algorithm")
        # `iat` is checked below with a clock-skew allowance: a server or laptop clock a second or two behind
        # Supabase's would otherwise reject a token the moment it is issued. `exp` stays strict.
        options = {"require": ["exp", "sub"], "verify_iat": False}
        claims = jwt.decode(token, key, algorithms=[alg], audience="authenticated", options=options,
                            issuer=f"{settings.supabase_url}/auth/v1" if settings.supabase_url else None)
        issued = claims.get("iat")
        if isinstance(issued, (int, float)) and issued > time.time() + IAT_SKEW_SECONDS:
            raise jwt.InvalidIssuedAtError("token was issued too far in the future")
        return UUID(str(claims["sub"]))
    except KeyServerUnavailable:
        log.exception("JWKS unavailable")
        raise HTTPException(503, "cannot verify the sign-in token right now (key server unreachable); try again")
    except (jwt.PyJWTError, ValueError) as exc:
        log.warning("bearer token rejected: %s: %s", type(exc).__name__, exc)       # the reason, never the token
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
