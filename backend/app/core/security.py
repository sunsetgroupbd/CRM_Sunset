import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.core.database import now_utc

ACCESS_TOKEN_TYPE = "access"
PASSWORD_MIN_LENGTH = 8
BCRYPT_MAX_BYTES = 72


# --------------------------------------------------------------------------- #
# Passwords
# --------------------------------------------------------------------------- #
def hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > BCRYPT_MAX_BYTES:
        # bcrypt silently truncates at 72 bytes; reject instead of losing entropy.
        raise ValueError("Password is too long.")
    return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:BCRYPT_MAX_BYTES], password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# Used when no account matches, so unknown and known Job IDs take the same time.
_DUMMY_HASH = bcrypt.hashpw(b"timing-equaliser", bcrypt.gensalt(rounds=12)).decode("utf-8")


def burn_password_check(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


# --------------------------------------------------------------------------- #
# JWT access tokens
# --------------------------------------------------------------------------- #
def create_access_token(
    user_id: str, extra: dict[str, Any] | None = None, token_version: int = 0
) -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": user_id,
        "type": ACCESS_TOKEN_TYPE,
        "iat": int(now.timestamp()),
        "tv": int(token_version or 0),
    }
    # ACCESS_TOKEN_MINUTES=0 (or less) issues a token with no expiry.
    expires_in = settings.access_token_minutes * 60 if settings.access_token_minutes > 0 else 0
    if expires_in > 0:
        payload["exp"] = int((now + timedelta(seconds=expires_in)).timestamp())
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm), expires_in


def decode_access_token(token: str) -> dict[str, Any]:
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    if payload.get("type") != ACCESS_TOKEN_TYPE:
        raise jwt.InvalidTokenError("Wrong token type")
    if not payload.get("sub"):
        raise jwt.InvalidTokenError("Missing subject")
    return payload


# --------------------------------------------------------------------------- #
# Refresh / reset tokens (random, stored only as SHA-256 hashes)
# --------------------------------------------------------------------------- #
def generate_opaque_token() -> str:
    return secrets.token_urlsafe(48)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def refresh_expiry() -> datetime:
    return now_utc() + timedelta(days=settings.refresh_token_days)


def reset_expiry() -> datetime:
    return now_utc() + timedelta(minutes=30)


# --------------------------------------------------------------------------- #
# Integration secret encryption (Fernet/AES-128-CBC + HMAC, key from env)
# --------------------------------------------------------------------------- #
def _fernet() -> Fernet:
    configured = settings.integration_encryption_key
    if configured:
        key = configured.encode("utf-8")
        if len(key) != 44:
            key = base64.urlsafe_b64encode(hashlib.sha256(key).digest())
    else:
        # Derive a separate key from JWT_SECRET if no dedicated key is supplied.
        key = base64.urlsafe_b64encode(hashlib.sha256(f"integrations:{settings.jwt_secret}".encode()).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:  # pragma: no cover - key rotation / corrupt row
        raise ValueError("Stored credential could not be decrypted.") from exc


def mask_secret(value: str) -> str:
    """Return a hint that never reveals the secret (e.g. '••••••4f2a')."""
    if not value:
        return ""
    visible = value[-4:] if len(value) > 8 else ""
    return f"••••••{visible}"
