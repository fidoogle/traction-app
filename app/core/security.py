import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.config import settings

ALGORITHM = "HS256"
ACCESS_TOKEN_COOKIE_NAME = "access_token"


def _bcrypt_input(password: str) -> bytes:
    # bcrypt only ever reads the first 72 bytes, and from 5.0 raises on more
    # instead of ignoring the rest. Cut here so long passphrases keep working.
    return password.encode("utf-8")[:72]


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_bcrypt_input(password), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(_bcrypt_input(password), hashed_password.encode("utf-8"))


def _password_stamp(hashed_password: str | None) -> str:
    """Marks which password a session was started with. Keyed with the secret,
    so the token reveals nothing about the stored hash."""
    key, message = settings.secret_key.encode("utf-8"), (hashed_password or "").encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:16]


def session_is_current(payload: dict[str, Any], hashed_password: str | None) -> bool:
    """False once the password has changed since the token was issued."""
    return hmac.compare_digest(str(payload.get("pwd", "")), _password_stamp(hashed_password))


def create_access_token(
    subject: str, hashed_password: str, expires_delta: timedelta | None = None
) -> str:
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    )
    payload: dict[str, Any] = {"sub": subject, "exp": expire, "pwd": _password_stamp(hashed_password)}
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
