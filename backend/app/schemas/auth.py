from datetime import date, datetime

from pydantic import EmailStr, Field, field_validator

from app.schemas.common import ORMModel


class LoginRequest(ORMModel):
    job_id: str = Field(min_length=1, max_length=30)
    password: str = Field(min_length=1, max_length=128)


class PermissionFlags(ORMModel):
    view_all: bool
    view: bool
    edit: bool
    delete: bool


class UserMe(ORMModel):
    id: str
    name: str
    email: EmailStr
    role_id: str
    role_name: str
    branch_id: str | None = None
    employee_id: str | None = None
    status: str
    permissions: dict[str, PermissionFlags]
    modules: list[str]
    password_reset_required: bool = False
    has_avatar: bool = False


class AccountEmployeeOut(ORMModel):
    employee_code: str
    full_name: str
    phone: str | None = None
    email: str | None = None
    department: str | None = None
    designation: str | None = None
    branch: str | None = None
    joining_date: date | None = None
    date_of_birth: date | None = None
    gender: str | None = None
    address: str | None = None
    total_experience_years: float | None = None
    real_estate_experience_years: float | None = None
    basic_salary: float = 0
    status: str


class AccountOut(ORMModel):
    id: str
    name: str
    email: EmailStr
    job_id: str | None = None
    role_name: str
    status: str
    branch: str | None = None
    last_login_at: datetime | None = None
    created_at: datetime
    has_avatar: bool = False
    employee: AccountEmployeeOut | None = None


class TokenResponse(ORMModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserMe


class RefreshRequest(ORMModel):
    refresh_token: str


class LogoutRequest(ORMModel):
    refresh_token: str | None = None


class ForgotPasswordRequest(ORMModel):
    email: EmailStr


class ForgotPasswordResponse(ORMModel):
    message: str
    reset_token: str | None = None


class ResetPasswordRequest(ORMModel):
    token: str = Field(min_length=10)
    new_password: str = Field(min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, value: str) -> str:
        if not any(char.isalpha() for char in value) or not any(char.isdigit() for char in value):
            raise ValueError("Password must contain at least one letter and one number.")
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password is too long. Use at most 72 bytes (fewer for non-English letters).")
        return value


class MessageResponse(ORMModel):
    message: str


class AuditLogOut(ORMModel):
    id: str
    user_id: str | None = None
    user_name: str | None = None
    action: str
    entity_type: str
    entity_id: str | None = None
    old_values: dict | list | None = None
    new_values: dict | list | None = None
    ip_address: str | None = None
    created_at: datetime
