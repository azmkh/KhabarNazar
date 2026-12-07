from typing import Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.common import UTCDateTime


class UserBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, description="User's full name")
    email: EmailStr = Field(..., description="User's unique email address")


def _clean_name(value: str) -> str:
    value = value.strip()
    if len(value) < 2:
        raise ValueError("Name must contain at least 2 non-whitespace characters")
    return value


def _password_fits_bcrypt(value: str) -> str:
    # bcrypt only accepts 72 bytes; Urdu characters take 2 bytes each in UTF-8.
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password is too long (maximum 72 bytes)")
    return value


class UserCreate(UserBase):
    password: str = Field(..., min_length=6, max_length=72, description="User's plaintext password")

    _strip_name = field_validator("name")(classmethod(lambda cls, value: _clean_name(value)))
    _password = field_validator("password")(classmethod(lambda cls, value: _password_fits_bcrypt(value)))


class UserUpdate(BaseModel):
    """PATCH /users/me: the fields a user may change on their own profile."""
    name: str = Field(..., min_length=2, max_length=100, description="New display name")

    _strip_name = field_validator("name")(classmethod(lambda cls, value: _clean_name(value)))


class PasswordChange(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=72)
    new_password: str = Field(..., min_length=6, max_length=72, description="New password, at least 6 characters")

    _password = field_validator("new_password")(classmethod(lambda cls, value: _password_fits_bcrypt(value)))


class UserResponse(UserBase):
    id: int
    role: str
    created_at: UTCDateTime
    updated_at: Optional[UTCDateTime] = None

    model_config = ConfigDict(from_attributes=True)
