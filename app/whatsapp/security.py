import hashlib
import hmac

from app.config import get_settings


def verify_meta_signature(body: bytes, header: str) -> bool:
    """Check X-Hub-Signature-256 against the raw body. Fails closed when unconfigured."""
    secret = get_settings().whatsapp_app_secret
    if not secret:
        return False
    digest = hmac.new(secret.get_secret_value().encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}".encode(), header.encode())


def verify_subscription_token(token: str) -> bool:
    expected = get_settings().whatsapp_verify_token
    return bool(expected) and hmac.compare_digest(
        expected.get_secret_value().encode() if expected else b"", token.encode()
    )
