"""Security Lock #3: Meta's X-Hub-Signature-256 over the RAW request body."""
import hashlib
import hmac


def sign(raw_body: bytes, app_secret: str) -> str:
    return "sha256=" + hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()


def verify_signature(raw_body: bytes, header: str, app_secret: str) -> bool:
    if not app_secret or not header:
        return False
    return hmac.compare_digest(sign(raw_body, app_secret).encode(), header.encode("utf-8", "replace"))
