"""Email + password sign-in through Supabase Auth (GoTrue). The backend only relays credentials to Supabase and
hands back the tokens it issues; it never stores a password or mints a token itself."""
from typing import Protocol

import httpx


class AuthRejected(Exception):
    pass


class AuthClient(Protocol):
    def password_login(self, email: str, password: str) -> dict: ...
    def refresh(self, refresh_token: str) -> dict: ...


class GoTrueClient:
    def __init__(self, supabase_url: str, anon_key: str):
        self._base = f"{supabase_url.rstrip('/')}/auth/v1"
        self._headers = {"apikey": anon_key, "Content-Type": "application/json"}

    def _token(self, grant: str, body: dict) -> dict:
        resp = httpx.post(f"{self._base}/token", params={"grant_type": grant}, headers=self._headers,
                          json=body, timeout=20)
        if resp.status_code in (400, 401, 403, 422):
            raise AuthRejected("invalid credentials")
        resp.raise_for_status()
        data = resp.json()
        return {k: data.get(k) for k in ("access_token", "refresh_token", "expires_in", "token_type")}

    def password_login(self, email: str, password: str) -> dict:
        return self._token("password", {"email": email, "password": password})

    def refresh(self, refresh_token: str) -> dict:
        return self._token("refresh_token", {"refresh_token": refresh_token})
