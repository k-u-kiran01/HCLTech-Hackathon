"""SHARED CONTRACT (owner: Integration Lead) — Authentication Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=72, description="bcrypt hashes at most 72 bytes")


class LoginRequest(BaseModel):
    """Accepts either username or email in `identifier`."""

    identifier: str = Field(..., min_length=3, max_length=128)
    password: str = Field(..., min_length=1, max_length=128)


class UserPublic(BaseModel):
    user_id: str
    username: str
    email: str
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserPublic


class LogoutResponse(BaseModel):
    message: str = "Logged out successfully"
