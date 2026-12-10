"""
Password hashing, JWT lifecycle management, and FastAPI auth dependencies (Agent 1).

Security design highlights:
1. Passwords are hashed with `bcrypt` (unique salt per user). Because bcrypt only
   processes up to 72 UTF-8 bytes, passwords longer than 72 bytes are rejected
   explicitly with HTTP 422 rather than silently truncated.
2. Access tokens are HS256-signed JWTs carrying `sub` (user_id), `jti` (unique
   token ID for revocation), `iat`, and `exp`.
3. `HTTPBearer(auto_error=False)` ensures missing or malformed Authorization
   headers always produce CodeSense's unified HTTP 401 `ErrorResponse` envelope.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import bcrypt
import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.api.errors import api_error
from app.config import settings
from app.db.crud import get_user_by_id, is_token_revoked
from app.db.database import get_db
from app.db.models import User
from app.schemas.rag import ErrorCode

BCRYPT_MAX_BYTES = 72

# `auto_error=False` lets us raise our own ErrorResponse (401 AUTH_INVALID_CREDENTIALS)
# instead of FastAPI's default 403/401 structure when the header is missing.
bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class TokenClaims:
    """Validated claims extracted from a Bearer JWT."""

    user_id: str
    jti: str
    issued_at: datetime
    expires_at: datetime


def hash_password(password: str) -> str:
    """
    Hash a plaintext password using bcrypt.

    Rejects passwords whose UTF-8 encoding exceeds 72 bytes with HTTP 422
    so passwords are never silently truncated by bcrypt.
    """
    raw = password.encode("utf-8")
    if len(raw) > BCRYPT_MAX_BYTES:
        raise api_error(
            422,
            ErrorCode.VALIDATION_ERROR,
            "Password must be at most 72 bytes when UTF-8 encoded.",
        )
    hashed = bcrypt.hashpw(raw, bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """
    Constant-time verification of a plaintext password against a stored bcrypt hash.

    Returns False safely if the candidate password exceeds 72 bytes or the hash is invalid.
    """
    raw = password.encode("utf-8")
    if len(raw) > BCRYPT_MAX_BYTES:
        return False
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(user_id: str) -> tuple[str, int]:
    """
    Create a signed HS256 JWT access token for `user_id`.

    Returns:
        `(encoded_token, expires_in_seconds)`
    """
    now = datetime.now(timezone.utc)
    expires_in_seconds = int(settings.jwt_expire_minutes) * 60
    expires_at = now + timedelta(seconds=expires_in_seconds)

    payload: dict[str, Any] = {
        "sub": user_id,
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return token, expires_in_seconds


def decode_access_token(token: str) -> TokenClaims:
    """
    Verify JWT signature and expiration and return typed `TokenClaims`.
    Raises HTTP 401 `AUTH_INVALID_CREDENTIALS` on any signature, format, or expiry error.
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "jti", "iat", "exp"]},
        )
    except jwt.PyJWTError:
        raise api_error(
            401,
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            "Invalid or expired authentication token.",
        )

    sub = payload.get("sub")
    jti = payload.get("jti")
    iat = payload.get("iat")
    exp = payload.get("exp")
    if not isinstance(sub, str) or not isinstance(jti, str):
        raise api_error(
            401,
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            "Invalid authentication token claims.",
        )

    return TokenClaims(
        user_id=sub,
        jti=jti,
        issued_at=datetime.fromtimestamp(int(iat), tz=timezone.utc),
        expires_at=datetime.fromtimestamp(int(exp), tz=timezone.utc),
    )


def get_current_token_claims(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> TokenClaims:
    """
    Extract, validate, and revocation-check the Bearer JWT from the request header.
    """
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise api_error(
            401,
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            "Authentication credentials were not provided.",
        )

    claims = decode_access_token(credentials.credentials)

    # Check if this token was explicitly invalidated via POST /api/auth/logout.
    if is_token_revoked(db, claims.jti):
        raise api_error(
            401,
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            "Authentication token has been revoked.",
        )

    return claims


def get_current_user(
    claims: TokenClaims = Depends(get_current_token_claims),
    db: Session = Depends(get_db),
) -> User:
    """
    FastAPI dependency returning the authenticated `User` ORM record.
    """
    user = get_user_by_id(db, claims.user_id)
    if user is None:
        raise api_error(
            401,
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            "User account for this token no longer exists.",
        )
    return user
