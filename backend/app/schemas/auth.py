"""Schemas for authentication, setup wizard, sessions, and Scoped API Tokens."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.base import SafeRequestModel

StrippedDisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
StrippedTokenName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class SetupStatusResponse(BaseModel):
    initialized: bool
    setup_allowed: bool


class SetupRequest(SafeRequestModel):
    username: str = Field(default="admin", min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    display_name: StrippedDisplayName = "Admin"
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(SafeRequestModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(SafeRequestModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ActorInfoResponse(BaseModel):
    user_id: str
    username: str
    display_name: str
    actor: str
    actor_type: str
    auth_method: str
    scopes: list[str]
    csrf_token: str | None = None


class CreateApiTokenRequest(SafeRequestModel):
    name: StrippedTokenName
    actor_label: str = Field(default="agent", min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    scopes: list[Literal["read", "write", "admin"]] = Field(default_factory=lambda: ["read", "write"])
    expires_in_days: int | None = Field(default=90, ge=1, le=3650)


class ApiTokenResponse(BaseModel):
    id: str
    name: str
    actor_label: str
    token_prefix: str
    scopes: list[str]
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class ApiTokenCreatedResponse(ApiTokenResponse):
    raw_token: str  # Returned ONCE at creation time only
