"""Lead imports: Excel template upload and the lead-fair CSV (executive code in the file name).

Both imports share one validation pass so the preview, the import and the error list always
agree. Row numbers are the row numbers a person sees in the spreadsheet (the header is row 1).
"""

import csv
import io
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import (
    employee_phone_for_user,
    record_assignment,
    require_assignable_user,
    team_for_user,
    try_clean_mobile,
    user_names,
)
from app.api.v1.crm.exports import xlsx_response
from app.core.audit import record_audit
from app.core.clock import local_today
from app.core.database import get_db, now_utc
from app.core.errors import AppError, not_found
from app.core.numbering import next_document_number
from app.core.permissions import can_view_all, get_permissions
from app.models import (
    CrmArea,
    CrmCampaign,
    CrmLead,
    CrmLeadCategory,
    CrmLeadNote,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmProfession,
    CrmProjectLookup,
    Employee,
    ImportJob,
    ImportJobError,
    User,
)
from app.services.employees import find_employee_by_code

router = APIRouter()
GROUP = "crm_import"
EXCEL_TYPE = "crm_leads_excel"
FAIR_TYPE = "crm_leads_fair_csv"
SKIPPED_PREFIX = "Skipped: "
EXAMPLE_MARKER = "this is an example row"
MAX_ROWS = 20000
MAX_IMPORT_BYTES = 10 * 1024 * 1024
# Same limits as the lead form / database columns.
FIELD_LIMITS = {
    "name": ("Name", 150),
    "organization": ("Organization", 150),
    "designation": ("Designation", 120),
    "address": ("Address", 1000),
    "remarks": ("Remarks", 4000),
}


async def read_import_file(file) -> bytes:
    """Read an uploaded import file, refusing anything over the size limit."""
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data.extend(chunk)
        if len(data) > MAX_IMPORT_BYTES:
            raise AppError(
                413,
                f"The file is too large. The maximum size is {MAX_IMPORT_BYTES // (1024 * 1024)} MB.",
                "file_too_large",
            )
    return bytes(data)

TEMPLATE_COLUMNS = [
    "Name",
    "Mobile",
    "Secondary Phone",
    "Email",
    "Address",
    "Organization",
    "Designation",
    "Profession",
    "Lead Source",
    "Campaign",
    "Lead Category",
    "Area",
    "Interested Project",
    "Assigned SE",
    "Assigned CR",
    "Stage",
    "Date",
    "Remarks",
]

COLUMN_KEYS = {
    "name": "name",
    "mobile": "mobile",
    "secondary phone": "secondary_phone",
    "email": "email",
    "address": "address",
    "organization": "organization",
    "designation": "designation",
    "profession": "profession",
    "lead source": "source",
    "source": "source",
    "campaign": "campaign",
    "lead category": "category",
    "category": "category",
    "area": "area",
    "interested project": "project",
    "project": "project",
    "assigned se": "assigned_sr",
    "assigned sr": "assigned_sr",
    "assigned cr": "assigned_cr",
    "stage": "stage",
    "date": "date",
    "remarks": "remarks",
}

LABELS = {
    "profession": ("Profession", CrmProfession),
    "source": ("Lead Source", CrmLeadSource),
    "category": ("Lead Category", CrmLeadCategory),
    "area": ("Area", CrmArea),
    "project": ("Interested Project", CrmProjectLookup),
    "campaign": ("Campaign", CrmCampaign),
    "stage": ("Stage", CrmLeadStage),
}


def _example_row() -> list[str]:
    return [
        "Example Lead",
        "01712345678",
        "",
        "lead@example.com",
        "House 1, Road 2, Dhaka",
        "Example Organization",
        "Manager",
        "Service",
        "Facebook",
        "",
        "Warm",
        "Dhanmondi",
        "",
        "",
        "",
        "New Lead",
        date.today().isoformat(),
        "This is an example row. Delete it before importing.",
    ]


# --------------------------------------------------------------------------- #
# Template
# --------------------------------------------------------------------------- #
@router.get("/imports/template")
def import_template(_user: User = Depends(require_permission(GROUP, "edit"))):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Leads"
    sheet.append(TEMPLATE_COLUMNS)
    sheet.append(_example_row())
    sheet.freeze_panes = "A2"
    for cell in sheet[1]:
        cell.font = cell.font.copy(bold=True)
    for index, column in enumerate(TEMPLATE_COLUMNS, start=1):
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = max(14, len(column) + 4)
    for cell in sheet["B"][1:] + sheet["C"][1:]:
        cell.number_format = "@"  # keep the leading zero of mobile numbers
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="crm-lead-import-template.xlsx"'},
    )


# --------------------------------------------------------------------------- #
# Reading files
# --------------------------------------------------------------------------- #
def _cell_text(value, *, phone: bool = False) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if phone and text.isdigit() and len(text) == 10 and text.startswith("1"):
        text = "0" + text  # Excel drops the leading zero of numeric cells
    return text


def _read_rows(filename: str, content: bytes, *, csv_only: bool = False) -> list[tuple[int, dict[str, str]]]:
    """Return ``(sheet_row_number, normalised_row)`` for every non-empty data row."""
    lower = filename.lower()
    raw_rows: list[tuple[int, dict]] = []
    if lower.endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AppError(422, "The CSV file must be saved as UTF-8.", "invalid_file_encoding")
        reader = csv.reader(io.StringIO(text))
        headers: list[str] | None = None
        try:
            for index, values in enumerate(reader, start=1):
                if headers is None:
                    headers = [value.strip() for value in values]
                    continue
                raw_rows.append((index, {headers[i]: v for i, v in enumerate(values) if i < len(headers)}))
                if len(raw_rows) > MAX_ROWS:
                    break
        except csv.Error:
            raise AppError(422, "That CSV file could not be read. Check that it is a plain CSV file.", "invalid_file")
    elif lower.endswith((".xlsx", ".xlsm")) and not csv_only:
        try:
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheet = workbook.active
            iterator = sheet.iter_rows(values_only=True)
            try:
                headers = [_cell_text(value) for value in next(iterator)]
            except StopIteration:
                return []
            for index, values in enumerate(iterator, start=2):
                raw_rows.append((index, {headers[i]: v for i, v in enumerate(values) if i < len(headers)}))
                if len(raw_rows) > MAX_ROWS:
                    break
        except AppError:
            raise
        except Exception:
            # Broken or hostile workbooks (bad XML, DOCTYPE, ...) are refused, never a 500.
            raise AppError(422, "That file could not be read as an Excel workbook.", "invalid_file")
    else:
        raise AppError(
            422,
            "Please upload a .csv file." if csv_only else "Please upload an .xlsx or .csv file.",
            "invalid_file_type",
        )

    if not raw_rows:
        return []
    known = {COLUMN_KEYS.get(str(key).strip().lower()) for key in raw_rows[0][1]}
    missing = [label for label, key in (("Name", "name"), ("Mobile", "mobile")) if key not in known]
    if missing:
        raise AppError(
            422,
            "The file needs these column headings in the first row: " + ", ".join(missing) + ". Download the template to see them.",
            "missing_columns",
        )
    result = []
    for number, raw in raw_rows:
        row: dict[str, str] = {}
        for key, value in raw.items():
            mapped = COLUMN_KEYS.get(str(key).strip().lower())
            if mapped and mapped not in row:
                row[mapped] = _cell_text(value, phone=mapped in {"mobile", "secondary_phone"})
        if any(row.values()):
            result.append((number, row))
    if len(result) > MAX_ROWS:
        raise AppError(422, f"Please import no more than {MAX_ROWS} rows at a time.", "too_many_rows")
    return result


# --------------------------------------------------------------------------- #
# Validation pass shared by preview and import
# --------------------------------------------------------------------------- #
def _name_map(db: Session, model) -> dict[str, str]:
    stmt = select(model)
    if hasattr(model, "is_active"):
        stmt = stmt.where(model.is_active.is_(True))
    return {row.name.strip().lower(): row.id for row in db.scalars(stmt).all()}


def _user_map(db: Session) -> tuple[dict[str, str], set[str]]:
    """Active CRM users found by name or email, plus the ids that have an employee mobile."""
    result: dict[str, str] = {}
    assignable: set[str] = set()
    for person in db.scalars(
        select(User).options(selectinload(User.employee)).where(User.status == "active")
    ).all():
        flags = get_permissions(db, person.role_id).get("crm") or {}
        if not (flags.get("view") or flags.get("view_all")):
            continue
        result.setdefault(person.name.strip().lower(), person.id)
        if person.email:
            result.setdefault(person.email.strip().lower(), person.id)
        if employee_phone_for_user(person):
            assignable.add(person.id)
    return result, assignable


def _parse_date(value: str, default: date) -> date:
    if not value:
        return default
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Date '{value}' is not a valid date. Use a format like 2026-01-31.")


@dataclass
class RowResult:
    number: int
    status: str  # ok | error | skipped
    message: str = ""
    data: dict = field(default_factory=dict)
    duplicate: str | None = None  # "file" | "existing"


@dataclass
class Evaluation:
    results: list[RowResult]
    unknown: Counter  # (column label, value) -> rows
    duplicate_in_file: int
    duplicate_existing: int

    @property
    def ok(self) -> list[RowResult]:
        return [item for item in self.results if item.status == "ok"]

    @property
    def errors(self) -> list[RowResult]:
        return [item for item in self.results if item.status == "error"]

    @property
    def skipped(self) -> list[RowResult]:
        return [item for item in self.results if item.status == "skipped"]


@dataclass
class Defaults:
    source_id: str | None = None
    category_id: str | None = None
    campaign_id: str | None = None
    stage_id: str | None = None
    assign_user_id: str | None = None
    fixed_sr_id: str | None = None  # lead fair: every row goes to this executive
    fallback_source_id: str | None = None  # lead fair: used when the file has no source value


def _check_default(db: Session, model, value: str | None, label: str) -> str | None:
    if not value:
        return None
    row = db.get(model, value)
    if row is None or getattr(row, "is_active", True) is False:
        raise AppError(422, f"The default {label} you chose does not exist or is inactive. Please pick another.", "invalid_default")
    return row.id


def _validate_defaults(
    db: Session,
    *,
    source_id: str | None,
    category_id: str | None,
    campaign_id: str | None,
    stage_id: str | None,
    assign_user_id: str | None,
    duplicate_mode: str,
) -> Defaults:
    if duplicate_mode not in {"skip", "error"}:
        raise AppError(422, "Choose how duplicates should be handled: skip them or report them as errors.", "invalid_duplicate_mode")
    assignee = None
    if assign_user_id:
        try:
            assignee = require_assignable_user(db, assign_user_id, "user to assign the leads to").id
        except AppError as exc:
            raise AppError(422, f"The default assign user is not valid. {exc.detail}", "invalid_default")
    return Defaults(
        source_id=_check_default(db, CrmLeadSource, source_id, "lead source"),
        category_id=_check_default(db, CrmLeadCategory, category_id, "lead category"),
        campaign_id=_check_default(db, CrmCampaign, campaign_id, "campaign"),
        stage_id=_check_default(db, CrmLeadStage, stage_id, "stage"),
        assign_user_id=assignee,
    )


def evaluate(
    db: Session, rows: list[tuple[int, dict[str, str]]], defaults: Defaults, duplicate_mode: str
) -> Evaluation:
    maps = {key: _name_map(db, model) for key, (_label, model) in LABELS.items()}
    users, assignable_ids = _user_map(db)
    existing = {
        mobile: code
        for mobile, code in db.execute(
            select(CrmLead.mobile, CrmLead.lead_code).where(CrmLead.is_deleted.is_(False))
        ).all()
    }
    seen: dict[str, int] = {}
    today = local_today(db)
    default_stage = defaults.stage_id or maps["stage"].get("new lead")
    unknown: Counter = Counter()
    results: list[RowResult] = []
    dup_file = dup_existing = 0

    for number, row in rows:
        problems: list[str] = []

        def lookup(key: str, label: str | None = None) -> str | None:
            value = row.get(key, "")
            if not value:
                return None
            found = maps[key].get(value.strip().lower())
            if not found:
                column = label or LABELS[key][0]
                problems.append(f"Unknown {column.lower()}: {value}")
                unknown[(column, value)] += 1
            return found

        def user_lookup(key: str, column: str) -> str | None:
            value = row.get(key, "")
            if not value:
                return None
            found = users.get(value.strip().lower())
            if not found:
                problems.append(f"Unknown {column.lower()}: {value}")
                unknown[(column, value)] += 1
            return found

        if EXAMPLE_MARKER in row.get("remarks", "").lower():
            results.append(RowResult(number, "skipped", SKIPPED_PREFIX + "this is the example row from the template."))
            continue

        name = row.get("name", "").strip()
        if len(name) < 2:
            problems.append("Name is required")
        for key, (column, limit) in FIELD_LIMITS.items():
            value = row.get(key, "") if key != "name" else name
            if len(value) > limit:
                problems.append(f"{column} is too long (at most {limit} characters)")
            if "\x00" in value:
                problems.append(f"{column} contains an invalid character")
        mobile = try_clean_mobile(row.get("mobile")) if row.get("mobile") else None
        if not mobile:
            problems.append("Mobile must be a valid 11-digit number starting with 01")
        secondary = None
        if row.get("secondary_phone"):
            secondary = try_clean_mobile(row["secondary_phone"])
            if not secondary:
                problems.append("Secondary phone must be a valid 11-digit number")
        email = None
        if row.get("email"):
            try:
                email = validate_email(row["email"], check_deliverability=False).normalized
            except EmailNotValidError:
                problems.append(f"Email is not valid: {row['email']}")
        try:
            lead_date = _parse_date(row.get("date", ""), today)
        except ValueError as exc:
            problems.append(str(exc))
            lead_date = today

        # Row values win; the screen's defaults fill the blanks.
        source_id = lookup("source") or defaults.source_id or defaults.fallback_source_id
        category_id = lookup("category") or defaults.category_id
        campaign_id = lookup("campaign") or defaults.campaign_id
        stage_id = lookup("stage") or default_stage
        profession_id = lookup("profession")
        area_id = lookup("area")
        project_id = lookup("project")
        if defaults.fixed_sr_id:
            sr_id = defaults.fixed_sr_id
        else:
            sr_id = user_lookup("assigned_sr", "Assigned SE") or defaults.assign_user_id
        cr_id = user_lookup("assigned_cr", "Assigned CR")
        if sr_id and sr_id not in assignable_ids:
            problems.append("Assigned SE has no mobile number, so leads cannot be assigned")
        if cr_id and cr_id not in assignable_ids:
            problems.append("Assigned CR has no mobile number, so leads cannot be assigned")

        if problems:
            results.append(RowResult(number, "error", "; ".join(problems)))
            continue

        duplicate = None
        if mobile in seen:
            duplicate = "file"
            dup_file += 1
            detail = f"Duplicate mobile number {mobile}: already on row {seen[mobile]} of this file"
        elif mobile in existing:
            duplicate = "existing"
            dup_existing += 1
            # The other lead may be outside the importer's scope, so its code is not shown.
            detail = f"Duplicate mobile number {mobile}: already used by an existing lead"
        if duplicate:
            if duplicate_mode == "error":
                results.append(RowResult(number, "error", detail, duplicate=duplicate))
            else:
                results.append(RowResult(number, "skipped", SKIPPED_PREFIX + detail, duplicate=duplicate))
            continue

        seen[mobile] = number
        results.append(
            RowResult(
                number,
                "ok",
                data={
                    "name": name,
                    "mobile": mobile,
                    "secondary_phone": secondary,
                    "email": email,
                    "address": row.get("address") or None,
                    "organization": row.get("organization") or None,
                    "designation": row.get("designation") or None,
                    "profession_id": profession_id,
                    "lead_source_id": source_id,
                    "campaign_id": campaign_id,
                    "lead_category_id": category_id,
                    "area_id": area_id,
                    "project_id": project_id,
                    "assigned_sr_id": sr_id,
                    "assigned_cr_id": cr_id,
                    "stage_id": stage_id,
                    "lead_date": lead_date,
                    "remarks": row.get("remarks") or None,
                },
            )
        )
    return Evaluation(results, unknown, dup_file, dup_existing)


def _summary(evaluation: Evaluation) -> dict:
    return {
        "rows": len(evaluation.results),
        "would_import": len(evaluation.ok),
        "would_fail": len(evaluation.errors),
        "would_skip": len(evaluation.skipped),
        "duplicate_in_file": evaluation.duplicate_in_file,
        "duplicate_existing": evaluation.duplicate_existing,
        "duplicate_rows": evaluation.duplicate_in_file + evaluation.duplicate_existing,
        "unknown_lookups": [
            {"column": column, "value": value, "rows": count}
            for (column, value), count in sorted(evaluation.unknown.items())
        ],
        "sample_errors": [
            {"row_number": item.number, "message": item.message} for item in evaluation.errors[:25]
        ],
    }


# --------------------------------------------------------------------------- #
# Excel import
# --------------------------------------------------------------------------- #
def _excel_defaults(db, source_id, category_id, campaign_id, stage_id, assign_user_id, duplicate_mode) -> Defaults:
    return _validate_defaults(
        db,
        source_id=source_id,
        category_id=category_id,
        campaign_id=campaign_id,
        stage_id=stage_id,
        assign_user_id=assign_user_id,
        duplicate_mode=duplicate_mode,
    )


@router.post("/imports/leads/preview")
async def preview_leads(
    file: UploadFile = File(...),
    source_id: str | None = Form(default=None),
    category_id: str | None = Form(default=None),
    campaign_id: str | None = Form(default=None),
    stage_id: str | None = Form(default=None),
    assign_user_id: str | None = Form(default=None),
    duplicate_mode: str = Form(default="skip"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "edit")),
):
    """Check the file without saving anything."""
    filename = os.path.basename(file.filename or "upload.xlsx")
    defaults = _excel_defaults(db, source_id, category_id, campaign_id, stage_id, assign_user_id, duplicate_mode)
    rows = _read_rows(filename, await read_import_file(file))
    return {"filename": filename, **_summary(evaluate(db, rows, defaults, duplicate_mode))}


@router.post("/imports/leads")
async def import_leads(
    request: Request,
    file: UploadFile = File(...),
    source_id: str | None = Form(default=None),
    category_id: str | None = Form(default=None),
    campaign_id: str | None = Form(default=None),
    stage_id: str | None = Form(default=None),
    assign_user_id: str | None = Form(default=None),
    duplicate_mode: str = Form(default="skip"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    filename = os.path.basename(file.filename or "upload.xlsx")
    defaults = _excel_defaults(db, source_id, category_id, campaign_id, stage_id, assign_user_id, duplicate_mode)
    rows = _read_rows(filename, await read_import_file(file))
    return _run_import(db, user, request, filename, EXCEL_TYPE, rows, defaults, duplicate_mode)


# --------------------------------------------------------------------------- #
# Lead fair CSV
# --------------------------------------------------------------------------- #
def _fair_executive(db: Session, filename: str) -> tuple[Employee, User, str]:
    base = os.path.basename(filename or "")
    if "_" not in base or not base.split("_", 1)[0].strip():
        raise AppError(
            422,
            "The file name must start with the executive's Job ID and an underscore, "
            "for example 20260001_lead-fair.csv.",
            "executive_code_missing",
        )
    code = base.split("_", 1)[0].strip()
    employee = find_employee_by_code(db, code)
    if employee is None:
        raise AppError(
            422,
            f"Executive code {code} from the file name was not found. Check the code at the start of the file name.",
            "executive_not_found",
        )
    if employee.status != "active":
        raise AppError(
            422,
            f"Executive {code} ({employee.full_name}) is not active, so leads cannot be assigned. "
            "Ask an administrator to reactivate the employee.",
            "executive_inactive",
        )
    user = db.scalar(select(User).where(User.employee_id == employee.id, User.status == "active"))
    if user is None:
        raise AppError(
            422,
            f"Executive {code} ({employee.full_name}) has no active login account, so the leads cannot be assigned.",
            "executive_without_user",
        )
    try:
        require_assignable_user(db, user.id, "executive")
    except AppError as exc:
        error_code = (
            "executive_phone_required"
            if exc.code == "employee_phone_required"
            else "executive_no_crm_access"
        )
        raise AppError(422, f"Executive {code}: {exc.detail}", error_code)
    return employee, user, code


def _fair_category(db: Session, filename: str) -> CrmLeadCategory | None:
    """A lead category named in the file name after the Job ID, e.g. 20260001_High Potential.csv.

    Case, spaces and hyphens are ignored, so "High-Potential" and "highpotential" match too.
    """
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    words = {_name_key(part) for part in stem.split("_")[1:] if _name_key(part)}
    if not words:
        return None
    for category in db.scalars(
        select(CrmLeadCategory).where(CrmLeadCategory.is_active.is_(True)).order_by(CrmLeadCategory.sort_order)
    ):
        if _name_key(category.name) in words:
            return category
    return None


def _name_key(text: str) -> str:
    return "".join(char for char in text.lower() if char.isalnum())


def _fair_defaults(db, executive: User, filename: str, category_id, campaign_id, stage_id, duplicate_mode) -> Defaults:
    defaults = _validate_defaults(
        db,
        source_id=None,
        category_id=category_id,
        campaign_id=campaign_id,
        stage_id=stage_id,
        assign_user_id=None,
        duplicate_mode=duplicate_mode,
    )
    fair = db.scalar(select(CrmLeadSource).where(func.lower(CrmLeadSource.name) == "lead fair", CrmLeadSource.is_active.is_(True)))
    if fair is None:
        raise AppError(422, "The lead source 'Lead Fair' is missing or inactive. Add it in CRM settings first.", "lead_fair_missing")
    defaults.fallback_source_id = fair.id
    defaults.fixed_sr_id = executive.id
    # A category in the file name beats the one picked on the page; a Category column still wins per row.
    named = _fair_category(db, filename)
    if named is not None:
        defaults.category_id = named.id
    return defaults


@router.post("/imports/fair/preview")
async def preview_fair(
    file: UploadFile = File(...),
    category_id: str | None = Form(default=None),
    campaign_id: str | None = Form(default=None),
    stage_id: str | None = Form(default=None),
    duplicate_mode: str = Form(default="skip"),
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "edit")),
):
    filename = os.path.basename(file.filename or "")
    employee, executive, code = _fair_executive(db, filename)
    defaults = _fair_defaults(db, executive, filename, category_id, campaign_id, stage_id, duplicate_mode)
    rows = _read_rows(filename, await read_import_file(file), csv_only=True)
    named = _fair_category(db, filename)
    category = named or (db.get(CrmLeadCategory, defaults.category_id) if defaults.category_id else None)
    summary = _summary(evaluate(db, rows, defaults, duplicate_mode))
    return {
        "filename": filename,
        "executive_code": code,
        "executive_name": employee.full_name,
        "user_id": executive.id,
        "user_name": executive.name,
        "valid_mobile_rows": summary["would_import"] + summary["duplicate_rows"],
        "default_source": "Lead Fair (unless the file has its own Source column)",
        "category_name": category.name if category else None,
        "category_from_file_name": named is not None,
        **summary,
    }


@router.post("/imports/fair")
async def import_fair(
    request: Request,
    file: UploadFile = File(...),
    category_id: str | None = Form(default=None),
    campaign_id: str | None = Form(default=None),
    stage_id: str | None = Form(default=None),
    duplicate_mode: str = Form(default="skip"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    filename = os.path.basename(file.filename or "")
    _employee, executive, _code = _fair_executive(db, filename)
    defaults = _fair_defaults(db, executive, filename, category_id, campaign_id, stage_id, duplicate_mode)
    rows = _read_rows(filename, await read_import_file(file), csv_only=True)
    return _run_import(db, user, request, filename, FAIR_TYPE, rows, defaults, duplicate_mode)


# --------------------------------------------------------------------------- #
# Writing the leads
# --------------------------------------------------------------------------- #
def _run_import(
    db: Session,
    user: User,
    request: Request,
    filename: str,
    import_type: str,
    rows: list[tuple[int, dict[str, str]]],
    defaults: Defaults,
    duplicate_mode: str,
) -> dict:
    evaluation = evaluate(db, rows, defaults, duplicate_mode)
    job = ImportJob(
        import_type=import_type,
        filename=filename[:255],
        status="processing",
        total_rows=len(evaluation.results),
        created_by=user.id,
    )
    db.add(job)
    db.flush()
    note = f"Imported from {filename}"
    for item in evaluation.ok:
        data = dict(item.data)
        remarks = data.pop("remarks")
        sr_id, cr_id = data["assigned_sr_id"], data["assigned_cr_id"]
        lead = CrmLead(
            lead_code=next_document_number("lead", session=db),
            status="active",
            team_id=team_for_user(db, sr_id) or team_for_user(db, cr_id),
            created_by=user.id,
            updated_by=user.id,
            **data,
        )
        db.add(lead)
        db.flush()
        db.add(
            CrmLeadStageHistory(
                lead_id=lead.id, to_stage_id=lead.stage_id, changed_by=user.id, reason="import", note=note
            )
        )
        if sr_id:
            record_assignment(db, lead, None, sr_id, "import", user.id, note, "sr")
        if cr_id:
            record_assignment(db, lead, None, cr_id, "import", user.id, note, "cr")
        if remarks:
            db.add(CrmLeadNote(lead_id=lead.id, note=remarks, created_by=user.id))
    for item in evaluation.errors + evaluation.skipped:
        db.add(ImportJobError(job_id=job.id, row_number=item.number, error_message=item.message[:500]))
    success, failed, skipped = len(evaluation.ok), len(evaluation.errors), len(evaluation.skipped)
    job.success_rows = success
    job.failed_rows = failed
    job.status = "failed" if failed and not success else ("completed_with_errors" if failed else "completed")
    job.completed_at = now_utc()
    record_audit(
        db,
        user.id,
        "import",
        "crm_lead",
        job.id,
        new_values={
            "filename": filename,
            "type": import_type,
            "total": len(evaluation.results),
            "success": success,
            "failed": failed,
            "skipped": skipped,
            "duplicate_mode": duplicate_mode,
        },
        request=request,
    )
    db.commit()
    return {
        "job_id": job.id,
        "message": f"Import finished. {success} lead(s) added, {failed} row(s) with errors, {skipped} row(s) skipped.",
        "total": len(evaluation.results),
        "success": success,
        "failed": failed,
        "skipped": skipped,
        "unknown_lookups": _summary(evaluation)["unknown_lookups"],
    }


# --------------------------------------------------------------------------- #
# History and error lists
# --------------------------------------------------------------------------- #
def _visible_job(db: Session, user: User, job_id: str) -> ImportJob:
    job = db.get(ImportJob, job_id)
    if job is None or job.import_type not in {EXCEL_TYPE, FAIR_TYPE}:
        raise not_found("Import")
    if job.created_by != user.id and not can_view_all(db, user, GROUP):
        raise not_found("Import")
    return job


@router.get("/imports/history")
def import_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    status: str | None = None,
    import_type: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """CRM lead import jobs. People without view-all see only their own imports."""
    stmt = select(ImportJob).where(ImportJob.import_type.in_([EXCEL_TYPE, FAIR_TYPE]))
    if not can_view_all(db, user, GROUP):
        stmt = stmt.where(ImportJob.created_by == user.id)
    if status:
        stmt = stmt.where(ImportJob.status == status)
    if import_type in {EXCEL_TYPE, FAIR_TYPE}:
        stmt = stmt.where(ImportJob.import_type == import_type)
    total = count_query(db, stmt)
    jobs = db.scalars(stmt.order_by(ImportJob.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    ids = [job.id for job in jobs]
    skipped: dict[str, int] = {}
    if ids:
        skipped = dict(
            db.execute(
                select(ImportJobError.job_id, func.count(ImportJobError.id))
                .where(ImportJobError.job_id.in_(ids), ImportJobError.error_message.like(SKIPPED_PREFIX + "%"))
                .group_by(ImportJobError.job_id)
            ).all()
        )
    names = user_names(db, [job.created_by for job in jobs])
    items = [
        {
            "id": job.id,
            "import_type": job.import_type,
            "filename": job.filename,
            "status": job.status,
            "total_rows": job.total_rows,
            "success_rows": job.success_rows,
            "failed_rows": job.failed_rows,
            "skipped_rows": skipped.get(job.id, 0),
            "created_by": job.created_by,
            "created_by_name": names.get(job.created_by or ""),
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        }
        for job in jobs
    ]
    return page_dict(items, total, page, page_size)


@router.get("/imports/{job_id}/errors")
def import_errors(
    job_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    job = _visible_job(db, user, job_id)
    stmt = select(ImportJobError).where(ImportJobError.job_id == job.id)
    total = count_query(db, stmt)
    rows = db.scalars(stmt.order_by(ImportJobError.row_number).offset((page - 1) * page_size).limit(page_size)).all()
    return page_dict(
        [
            {
                "id": row.id,
                "row_number": row.row_number,
                "result": "Skipped" if row.error_message.startswith(SKIPPED_PREFIX) else "Error",
                "message": row.error_message.removeprefix(SKIPPED_PREFIX),
            }
            for row in rows
        ],
        total,
        page,
        page_size,
    )


@router.get("/imports/{job_id}/errors.xlsx")
def import_errors_xlsx(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    job = _visible_job(db, user, job_id)
    rows = db.scalars(
        select(ImportJobError).where(ImportJobError.job_id == job.id).order_by(ImportJobError.row_number)
    ).all()
    data = [
        {
            "row": row.row_number,
            "result": "Skipped" if row.error_message.startswith(SKIPPED_PREFIX) else "Error",
            "message": row.error_message.removeprefix(SKIPPED_PREFIX),
        }
        for row in rows
    ]
    summary = {
        "File": job.filename,
        "Total rows": job.total_rows,
        "Imported": job.success_rows,
        "Errors": job.failed_rows,
        "Skipped": sum(1 for item in data if item["result"] == "Skipped"),
    }
    return xlsx_response(
        f"import-errors-{job.created_at:%Y%m%d}.xlsx",
        [("row", "Row"), ("result", "Result"), ("message", "Problem")],
        data,
        summary=summary,
    )
