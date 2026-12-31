"""Request and response shapes for accounts and sign-in. No response contains the password hash."""
from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _validate_tz(value: str) -> str:
    """Accept only real IANA timezone names, such as "Asia/Kolkata"."""
    try:
        ZoneInfo(value)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("Unknown timezone") from exc
    return value


# The password limits also stop very long input, which would be slow to hash.
class RegisterIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v: str) -> str:
        return _validate_tz(v)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Name is required")
        return v


# No minimum length here: a short password is simply wrong, not an invalid request.
class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    timezone: str
    created_at: datetime


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v: str | None) -> str | None:
        return _validate_tz(v) if v is not None else None


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
