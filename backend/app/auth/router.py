"""
Authentication REST endpoints (Agent 1 — Contract §5.1).

Endpoints:
- POST /api/auth/register -> 201 TokenResponse
- POST /api/auth/login    -> 200 TokenResponse (username OR email)
- POST /api/auth/logout   -> 200 LogoutResponse (revokes current JWT `jti`)
- GET  /api/auth/me       -> 200 UserPublic
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.errors import api_error
from app.auth.security import (
    TokenClaims,
    create_access_token,
    get_current_token_claims,
    get_current_user,
    hash_password,
    verify_password,
)
from app.db.crud import (
    create_user,
    get_user_by_email,
    get_user_by_identifier,
    get_user_by_username,
    revoke_token,
    user_to_public,
)
from app.db.database import get_db
from app.db.models import User
from app.schemas.auth import (
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    TokenResponse,
    UserPublic,
)
from app.schemas.rag import ErrorCode

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """Register a new user account and immediately issue a Bearer JWT."""
    # Check both username and email before hashing to give a clean 409 conflict.
    if get_user_by_username(db, payload.username.strip()) is not None:
        raise api_error(
            status.HTTP_409_CONFLICT,
            ErrorCode.AUTH_CONFLICT,
            "A user with this username or email already exists.",
        )
    if get_user_by_email(db, str(payload.email).strip().lower()) is not None:
        raise api_error(
            status.HTTP_409_CONFLICT,
            ErrorCode.AUTH_CONFLICT,
            "A user with this username or email already exists.",
        )

    password_hash = hash_password(payload.password)
    try:
        user = create_user(
            db,
            username=payload.username,
            email=str(payload.email),
            password_hash=password_hash,
        )
    except IntegrityError:
        db.rollback()
        raise api_error(
            status.HTTP_409_CONFLICT,
            ErrorCode.AUTH_CONFLICT,
            "A user with this username or email already exists.",
        )

    token, expires_in = create_access_token(user.user_id)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in_seconds=expires_in,
        user=user_to_public(user),
    )


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """
    Authenticate by username OR email.

    Security note: Unknown accounts and wrong passwords intentionally return
    the exact same HTTP 401 message so attackers cannot enumerate registered users.
    """
    user = get_user_by_identifier(db, payload.identifier)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise api_error(
            status.HTTP_401_UNAUTHORIZED,
            ErrorCode.AUTH_INVALID_CREDENTIALS,
            "Invalid username/email or password.",
        )

    token, expires_in = create_access_token(user.user_id)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in_seconds=expires_in,
        user=user_to_public(user),
    )


@router.post("/logout", response_model=LogoutResponse)
def logout(
    claims: TokenClaims = Depends(get_current_token_claims),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LogoutResponse:
    """Revoke the caller's current JWT by persisting its `jti` in `revoked_tokens`."""
    revoke_token(db, jti=claims.jti, expires_at=claims.expires_at)
    return LogoutResponse()


@router.get("/me", response_model=UserPublic)
def me(current_user: User = Depends(get_current_user)) -> UserPublic:
    """Return the public profile of the currently authenticated user."""
    return user_to_public(current_user)
