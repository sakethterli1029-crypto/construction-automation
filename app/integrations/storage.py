"""Private Supabase Storage (Security Lock #4): upload + short-lived signed URLs.

The database stores only the "<bucket>/<object path>" string, never a URL.
"""
from typing import Protocol

import httpx


class MediaStorage(Protocol):
    def upload_private(self, object_path: str, data: bytes, content_type: str) -> str: ...
    def signed_url(self, storage_path: str, expires_in: int) -> str: ...


class SupabaseStorage:
    def __init__(self, supabase_url: str, service_role_key: str, bucket: str):
        self._base = f"{supabase_url.rstrip('/')}/storage/v1"
        self._bucket = bucket
        self._headers = {"Authorization": f"Bearer {service_role_key}", "apikey": service_role_key}

    def upload_private(self, object_path: str, data: bytes, content_type: str) -> str:
        resp = httpx.post(
            f"{self._base}/object/{self._bucket}/{object_path}",
            headers={**self._headers, "Content-Type": content_type, "x-upsert": "true"},
            content=data, timeout=60,
        )
        resp.raise_for_status()
        return f"{self._bucket}/{object_path}"

    def signed_url(self, storage_path: str, expires_in: int) -> str:
        resp = httpx.post(f"{self._base}/object/sign/{storage_path}", headers=self._headers,
                          json={"expiresIn": expires_in}, timeout=30)
        resp.raise_for_status()
        return f"{self._base}{resp.json()['signedURL']}"
