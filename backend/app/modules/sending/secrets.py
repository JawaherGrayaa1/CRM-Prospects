"""Mailbox password encryption and unsubscribe tokens. Both keys come from one setting."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


def _key(purpose: str) -> bytes:
    s = get_settings()
    secret = s.mail_secret.get_secret_value() if s.mail_secret else ""
    return hmac.digest(
        (secret or s.jwt_secret.get_secret_value()).encode(), purpose.encode(), "sha256"
    )


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_key("mailbox-password")))


def encrypt(password: str) -> str:
    return _fernet().encrypt(password.encode()).decode()


def decrypt(token: str) -> str | None:
    """None when the key changed: the mailbox must be connected again."""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def unsubscribe_token(tenant_id: UUID, send_id: UUID) -> str:
    """Carries the tenant because the recipient has no session, and is signed so nobody can
    unsubscribe (or look up) an address they did not receive an email on."""
    data = tenant_id.bytes + send_id.bytes
    mac = hmac.digest(_key("unsubscribe"), data, hashlib.sha256)[:16]
    return base64.urlsafe_b64encode(data + mac).decode().rstrip("=")


def read_unsubscribe_token(token: str) -> tuple[UUID, UUID] | None:
    try:
        raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) != 48:
        return None
    mac = hmac.digest(_key("unsubscribe"), raw[:32], hashlib.sha256)[:16]
    if not hmac.compare_digest(mac, raw[32:]):
        return None
    return UUID(bytes=raw[:16]), UUID(bytes=raw[16:32])
