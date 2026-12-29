from datetime import date, datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.schemas.common import ORMModel

PHONE_PATTERN_MESSAGE = "Mobile number must be 11 digits and start with 01."


class MessageResponse(BaseModel):
    message: str


def password_within_bcrypt_limit(value: str) -> str:
    """bcrypt only uses 72 bytes; refuse longer (often multi-byte) passwords instead of failing later."""
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password is too long. Use at most 72 bytes (fewer for non-English letters).")
    return value


def clean_bd_mobile(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    digits = "".join(char for char in value if char.isdigit())
    if len(digits) == 13 and digits.startswith("880"):
        digits = "0" + digits[3:]
    if len(digits) != 11 or not digits.startswith("01") or digits[2] not in "3456789":
        raise ValueError(PHONE_PATTERN_MESSAGE)
    return digits


# --------------------------------------------------------------------------- #
# Branches / departments / designations
# --------------------------------------------------------------------------- #
class BranchPayload(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    code: str = Field(min_length=2, max_length=30)
    address: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=20)
    email: EmailStr | None = None
    is_active: bool = True


class BranchOut(ORMModel):
    id: str
    name: str
    code: str
    address: str | None
    phone: str | None
    email: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DepartmentPayload(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=30)
    is_active: bool = True


class DepartmentOut(ORMModel):
    id: str
    name: str
    code: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DesignationPayload(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    code: str = Field(min_length=2, max_length=30)
    department_id: str | None = None
    is_active: bool = True


class DesignationOut(ORMModel):
    id: str
    name: str
    code: str
    department_id: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------- #
# Employees
# --------------------------------------------------------------------------- #
class SalesTargetIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    target_amount: float = Field(default=0, ge=0)
    collection_amount: float = Field(default=0, ge=0)


class EmployeePayload(BaseModel):
    employee_code: str = Field(min_length=2, max_length=30)
    full_name: str = Field(min_length=2, max_length=150)
    department_id: str | None = None
    designation_id: str | None = None
    branch_id: str | None = None
    phone: str
    email: EmailStr | None = None
    joining_date: date | None = None
    date_of_birth: date | None = None
    gender: str | None = Field(default=None, max_length=20)
    address: str | None = None
    basic_salary: float = Field(default=0, ge=0)
    total_experience_years: float | None = Field(default=None, ge=0, le=70)
    real_estate_experience_years: float | None = Field(default=None, ge=0, le=70)
    # None leaves the yearly targets as they are; a list replaces them.
    sales_targets: list[SalesTargetIn] | None = None
    status: str = Field(default="active", pattern="^(active|inactive)$")

    @field_validator("sales_targets")
    @classmethod
    def _one_row_per_year(cls, rows: list[SalesTargetIn] | None) -> list[SalesTargetIn] | None:
        if rows is None:
            return None
        years = [row.year for row in rows]
        duplicates = sorted({year for year in years if years.count(year) > 1})
        if duplicates:
            raise ValueError(f"Each year can appear only once ({', '.join(map(str, duplicates))}).")
        return rows

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if value is None or not str(value).strip():
            raise ValueError("Mobile number is required.")
        cleaned = clean_bd_mobile(value)
        if not cleaned:
            raise ValueError("Mobile number is required.")
        return cleaned


class SalesTargetOut(ORMModel):
    year: int
    target_amount: float
    collection_amount: float


class EmployeeOut(ORMModel):
    id: str
    employee_code: str
    full_name: str
    department_id: str | None
    designation_id: str | None
    branch_id: str | None
    phone: str | None
    email: str | None
    joining_date: date | None
    date_of_birth: date | None
    gender: str | None
    address: str | None
    basic_salary: float
    total_experience_years: float | None = None
    real_estate_experience_years: float | None = None
    sales_targets: list[SalesTargetOut] = []
    status: str
    level: str = "employee"
    gl_employee_id: str | None = None
    co_employee_id: str | None = None
    tl_employee_id: str | None = None
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------- #
# People: one employee record plus its sign-in account
# --------------------------------------------------------------------------- #
class PersonPayload(EmployeePayload):
    """Employee fields, the sales chain and the sign-in account in one form."""

    employee_code: str | None = Field(default=None, max_length=30)
    level: str = Field(default="employee", pattern="^(admin|gl|co|tl|employee)$")
    gl_employee_id: str | None = None
    co_employee_id: str | None = None
    tl_employee_id: str | None = None
    # Empty role: no sign-in account (only allowed while the person has none).
    role_id: str | None = None
    password: str | None = Field(default=None, min_length=8, max_length=72)

    @field_validator("employee_code")
    @classmethod
    def _strip_code(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    @field_validator("password")
    @classmethod
    def _password_bytes(cls, value: str | None) -> str | None:
        return password_within_bcrypt_limit(value) if value else value


class PersonOut(EmployeeOut):
    job_id: str
    name: str
    level_label: str
    gl_name: str | None = None
    co_name: str | None = None
    tl_name: str | None = None
    user_id: str | None = None
    role_id: str | None = None
    role_name: str | None = None
    last_login_at: datetime | None = None


class BoardPersonOut(BaseModel):
    id: str
    name: str
    job_id: str
    level: str
    gl_employee_id: str | None = None
    co_employee_id: str | None = None
    tl_employee_id: str | None = None
    has_login: bool = False


class ChainUpdate(BaseModel):
    gl_employee_id: str | None = None
    co_employee_id: str | None = None
    tl_employee_id: str | None = None


class ChainPersonOut(BaseModel):
    id: str
    name: str
    job_id: str
    level: str
    gl_employee_id: str | None = None
    co_employee_id: str | None = None
    tl_employee_id: str | None = None


# --------------------------------------------------------------------------- #
# Roles / permissions
# --------------------------------------------------------------------------- #
class RolePayload(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    slug: str = Field(min_length=2, max_length=80, pattern="^[a-z0-9_]+$")
    description: str | None = Field(default=None, max_length=255)


class RoleOut(ORMModel):
    id: str
    name: str
    slug: str
    description: str | None
    is_system: bool
    created_at: datetime


class PermissionGroupOut(ORMModel):
    id: str
    code: str
    name: str
    module: str
    sort_order: int


class PermissionRow(BaseModel):
    group_id: str
    view_all: bool = False
    view: bool = False
    edit: bool = False
    delete: bool = False


class PermissionMatrixOut(ORMModel):
    role_id: str
    role_name: str
    groups: list[PermissionGroupOut]
    permissions: list[PermissionRow]


class PermissionMatrixUpdate(BaseModel):
    permissions: list[PermissionRow]


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #
class UserCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    role_id: str
    branch_id: str | None = None
    # Link an existing employee, or leave it empty to create one for this user.
    employee_id: str | None = None
    # Code for the new employee record; blank means the next free code (e.g. 20260001).
    employee_code: str | None = Field(default=None, max_length=30)
    status: str = Field(default="active", pattern="^(active|inactive)$")

    @field_validator("employee_code")
    @classmethod
    def _strip_code(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None

    @field_validator("password")
    @classmethod
    def _password_bytes(cls, value: str) -> str:
        return password_within_bcrypt_limit(value)


class UserUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str | None = Field(default=None, min_length=8, max_length=72)
    role_id: str
    branch_id: str | None = None
    employee_id: str | None = None
    status: str = Field(default="active", pattern="^(active|inactive)$")

    @field_validator("password")
    @classmethod
    def _password_bytes(cls, value: str | None) -> str | None:
        return password_within_bcrypt_limit(value) if value else value


class UserOut(ORMModel):
    id: str
    name: str
    email: EmailStr
    role_id: str
    branch_id: str | None
    employee_id: str | None
    job_id: str | None = None
    status: str
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UserOption(ORMModel):
    id: str
    name: str
    email: str


# --------------------------------------------------------------------------- #
# Approvals
# --------------------------------------------------------------------------- #
class ApprovalStepPayload(BaseModel):
    layer: int = Field(ge=1, le=20)
    name: str | None = Field(default=None, max_length=120)
    approver_user_id: str | None = None
    approver_role_id: str | None = None


class ApprovalWorkflowPayload(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    document_type: str = Field(min_length=2, max_length=60, pattern="^[a-z0-9_]+$")
    description: str | None = Field(default=None, max_length=255)
    is_active: bool = True
    steps: list[ApprovalStepPayload] = []


class ApprovalStepOut(ORMModel):
    id: str
    layer: int
    name: str | None
    approver_user_id: str | None
    approver_role_id: str | None


class ApprovalWorkflowOut(ORMModel):
    id: str
    name: str
    document_type: str
    description: str | None
    is_active: bool
    steps: list[ApprovalStepOut]
    created_at: datetime


class ApprovalSubmit(BaseModel):
    document_type: str = Field(min_length=2, max_length=60)
    document_id: str = Field(min_length=1, max_length=36)
    document_number: str | None = Field(default=None, max_length=60)
    notes: str | None = None


class ApprovalActionPayload(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=500)


class ApprovalActionOut(ORMModel):
    id: str
    layer: int
    action: str
    acted_by: str | None
    actor_name: str | None = None
    comment: str | None
    created_at: datetime


class ApprovalRequestOut(ORMModel):
    id: str
    workflow_id: str | None
    document_type: str
    document_id: str
    document_number: str | None
    status: str
    current_layer: int
    total_layers: int
    submitted_by: str
    submitter_name: str | None = None
    submitted_at: datetime
    completed_at: datetime | None
    notes: str | None
    actions: list[ApprovalActionOut] = []


# --------------------------------------------------------------------------- #
# Settings / modules / templates / integrations
# --------------------------------------------------------------------------- #
class SettingOut(ORMModel):
    id: str
    key: str
    value: object | None = None
    group_name: str
    description: str | None
    updated_at: datetime


class SettingUpdate(BaseModel):
    value: object | None = None


class ModuleOut(ORMModel):
    id: str
    code: str
    name: str
    description: str | None
    is_enabled: bool
    sort_order: int


class ModuleUpdate(BaseModel):
    is_enabled: bool


class FinancialYearPayload(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    start_date: date
    end_date: date
    is_current: bool = False
    is_closed: bool = False

    @field_validator("end_date")
    @classmethod
    def end_after_start(cls, value: date, info):
        start = info.data.get("start_date")
        if start and value < start:
            raise ValueError("End date must be after the start date.")
        return value


class FinancialYearOut(ORMModel):
    id: str
    name: str
    start_date: date
    end_date: date
    is_current: bool
    is_closed: bool
    created_at: datetime


class SmsTemplatePayload(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    trigger_key: str = Field(min_length=2, max_length=60)
    body: str = Field(min_length=2)
    is_active: bool = True


class SmsTemplateOut(ORMModel):
    id: str
    name: str
    trigger_key: str
    body: str
    is_active: bool
    created_at: datetime


class PrintTemplatePayload(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    document_type: str = Field(min_length=2, max_length=60)
    header: str | None = None
    footer: str | None = None
    terms: str | None = None
    signature: str | None = Field(default=None, max_length=150)
    is_default: bool = False


class PrintTemplateOut(ORMModel):
    id: str
    name: str
    document_type: str
    header: str | None
    footer: str | None
    terms: str | None
    signature: str | None
    is_default: bool
    created_at: datetime


class IntegrationCredentialOut(ORMModel):
    id: str
    provider: str
    key_name: str
    masked_hint: str
    is_active: bool
    updated_at: datetime


class IntegrationUpsert(BaseModel):
    value: str = Field(min_length=1, max_length=2000)
    is_active: bool = True


# --------------------------------------------------------------------------- #
# Notifications / attachments / imports
# --------------------------------------------------------------------------- #
class NotificationOut(ORMModel):
    id: str
    title: str
    message: str
    notification_type: str
    entity_type: str | None
    entity_id: str | None
    is_read: bool
    created_at: datetime


class AttachmentOut(ORMModel):
    id: str
    entity_type: str
    entity_id: str
    filename: str
    mime_type: str
    size_bytes: int
    uploaded_by: str | None
    created_at: datetime


class ImportJobErrorOut(ORMModel):
    id: str
    row_number: int
    error_message: str


class ImportJobOut(ORMModel):
    id: str
    import_type: str
    filename: str
    status: str
    total_rows: int
    success_rows: int
    failed_rows: int
    created_by: str | None
    created_at: datetime
    completed_at: datetime | None
    errors: list[ImportJobErrorOut] = []
