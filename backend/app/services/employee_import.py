"""Validate and import sales employee details from the HR JSON export.

    python -m app.employee_import employees.json            # show what would change
    python -m app.employee_import employees.json --apply    # save the changes
    python -m app.employee_import - --apply < employees.json

Existing employees are matched by Job ID (employee_code) and full name. Only
missing details are filled on an existing employee; other fields are left as
they are. New employees are added with the Job ID from the file. A valid
11-digit Bangladeshi mobile number is required for every row.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.models import Department, Designation, Employee

MOBILE_MESSAGE = "mobile number is required (11 digits starting with 01)."
DATE_FORMATS = ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y")

# HR export labels -> one clean title per role.
DESIGNATION_ALIASES = {
    "assistantmanagersalesmarketing": "Assistant Manager (Sales & Marketing)",
    "asstmanagersalesmarketing": "Assistant Manager (Sales & Marketing)",
    "assistantmanagersm": "Assistant Manager (Sales & Marketing)",
    "asstmanagersm": "Assistant Manager (Sales & Marketing)",
    "deputymanagersalesmarketing": "Deputy Manager (Sales & Marketing)",
    "managersalesmarketing": "Manager (Sales & Marketing)",
    "jrassistantmanagersalesmarketing": "Jr. Assistant Manager (Sales & Marketing)",
    "jrasstmanagersalesmarketing": "Jr. Assistant Manager (Sales & Marketing)",
    "srexecutivesalesmarketing": "Sr. Executive (Sales & Marketing)",
    "srexecutivesm": "Sr. Executive (Sales & Marketing)",
    "jrexecutivesalesmarketing": "Jr. Executive (Sales & Marketing)",
    "jrexecutivesm": "Jr. Executive (Sales & Marketing)",
    "executivesalesmarketing": "Executive (Sales & Marketing)",
    "executivesm": "Executive (Sales & Marketing)",
}


@dataclass
class EmployeeRow:
    row: int
    code: str
    name: str
    mobile: str
    joining_date: date | None
    department: str
    designation: str | None
    status: str
    name_key: str


@dataclass
class RowError:
    row: int
    code: str
    name: str
    message: str


@dataclass
class EmployeeChange:
    row: EmployeeRow
    employee: Employee | None
    fields: list[str] = field(default_factory=list)


@dataclass
class EmployeeImportResult:
    total: int = 0
    valid: int = 0
    errors: list[RowError] = field(default_factory=list)
    creates: list[EmployeeRow] = field(default_factory=list)
    updates: list[EmployeeChange] = field(default_factory=list)
    unchanged: list[EmployeeRow] = field(default_factory=list)
    skipped: list[tuple[EmployeeRow, str]] = field(default_factory=list)
    applied: bool = False


def _text(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _name_key(value: str) -> str:
    return " ".join("".join(char if char.isalnum() else " " for char in value.casefold()).split())


def _compact_key(value: str) -> str:
    return "".join(char for char in value.casefold() if char.isalnum())


def _is_valid_mobile(value: Any) -> bool:
    digits = "".join(char for char in str(value or "") if char.isdigit())
    return len(digits) == 11 and digits.startswith("01") and digits[2] in "3456789"


def normalize_mobile(raw: Any) -> str | None:
    """Return a clean 11-digit mobile from a 10-digit corporate SIM or a /-separated list."""
    for part in str(raw or "").split("/"):
        digits = "".join(char for char in part if char.isdigit())
        if len(digits) == 10 and digits.startswith("13"):
            digits = "0" + digits
        elif len(digits) == 13 and digits.startswith("880"):
            digits = "0" + digits[3:]
        if len(digits) == 11 and digits.startswith("01") and digits[2] in "3456789":
            return digits
    return None


def _parse_date(raw: Any) -> date | None:
    text = _text(raw)
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"joining date {text!r} is not a valid date.")


def _designation_name(raw: Any) -> str | None:
    text = _text(raw)
    if not text:
        return None
    return DESIGNATION_ALIASES.get(_compact_key(text), text)


def parse_employees(payload: Any) -> tuple[list[EmployeeRow], list[RowError]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("employees"), list):
        raise ValueError("The file must be a JSON object with an employees list.")
    default_department = _text(payload.get("department")) or "Sales"
    rows: list[EmployeeRow] = []
    errors: list[RowError] = []
    items = payload["employees"]
    ids = Counter(
        _text(item.get("id")).upper()
        for item in items
        if isinstance(item, dict) and _text(item.get("id"))
    )
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            errors.append(RowError(index, "", "", "row is not an object."))
            continue
        row_number = item.get("sl") if isinstance(item.get("sl"), int) else index
        code = _text(item.get("id"))
        name = _text(item.get("name"))
        problems: list[str] = []
        if not code:
            problems.append("ID is required.")
        elif len(code) > 30:
            problems.append("ID is longer than 30 characters.")
        elif ids[code.upper()] > 1:
            problems.append(f"duplicate ID {code} in the file.")
        if not name:
            problems.append("name is required.")
        elif len(name) > 150:
            problems.append("name is longer than 150 characters.")
        mobile = normalize_mobile(item.get("corporate_sim"))
        if mobile is None:
            problems.append(MOBILE_MESSAGE)
        try:
            joining_date = _parse_date(item.get("joining_date"))
        except ValueError as exc:
            problems.append(str(exc))
            joining_date = None
        status_text = _text(item.get("status")).lower() or "active"
        if status_text not in {"active", "inactive"}:
            problems.append(f"status {status_text!r} is not active or inactive.")
        if problems:
            errors.append(RowError(row_number, code, name, " ".join(problems)))
            continue
        rows.append(
            EmployeeRow(
                row=row_number,
                code=code,
                name=name,
                mobile=mobile,
                joining_date=joining_date,
                department=_text(item.get("department")) or default_department,
                designation=_designation_name(item.get("designation")),
                status=status_text,
                name_key=_name_key(name),
            )
        )
    return rows, errors


def _find_department(db: Session, name: str) -> Department | None:
    return db.scalar(
        select(Department).where(func.lower(func.trim(Department.name)) == name.strip().lower())
    )


def _find_designation(db: Session, name: str) -> Designation | None:
    key = _compact_key(name)
    for item in db.scalars(select(Designation)).all():
        if _compact_key(item.name) == key:
            return item
    return None


def _unique_code(db: Session, model, base: str) -> str:
    clean = "".join(char if char.isalnum() else "_" for char in base.upper()).strip("_") or "EMP"
    clean = clean[:24]
    code = clean
    number = 2
    while db.scalar(select(model.id).where(func.lower(model.code) == code.lower())):
        code = f"{clean[:26]}_{number}"
        number += 1
    return code


def _resolve_department(db: Session, name: str) -> Department:
    department = _find_department(db, name)
    if department is not None:
        return department
    department = Department(name=name, code=_unique_code(db, Department, name))
    db.add(department)
    db.flush()
    return department


def _resolve_designation(db: Session, name: str | None, department_id: str | None) -> Designation | None:
    if not name:
        return None
    designation = _find_designation(db, name)
    if designation is not None:
        return designation
    designation = Designation(
        name=name,
        code=_unique_code(db, Designation, name),
        department_id=department_id,
    )
    db.add(designation)
    db.flush()
    return designation


def _audit(db: Session, action: str, employee: Employee, old: dict | None = None, new: dict | None = None) -> None:
    record_audit(
        db,
        None,
        action,
        "employee",
        employee.id,
        old_values=old,
        new_values={"source": "employee_import", **(new or {})},
    )


def import_employees(db: Session, payload: Any, apply: bool = False) -> EmployeeImportResult:
    rows, errors = parse_employees(payload)
    result = EmployeeImportResult(total=len(rows) + len(errors), valid=len(rows), errors=errors, applied=apply)
    employees = db.scalars(select(Employee)).all()
    by_code = {item.employee_code.strip().upper(): item for item in employees}
    by_name: dict[str, list[Employee]] = defaultdict(list)
    for item in employees:
        by_name[_name_key(item.full_name)].append(item)
    name_counts = Counter(row.name_key for row in rows)

    for row in rows:
        existing = by_code.get(row.code.upper())
        if existing is not None:
            if _name_key(existing.full_name) != row.name_key:
                result.skipped.append(
                    (row, f'ID {row.code} belongs to "{existing.full_name}", not "{row.name}".')
                )
                continue
            changes: list[str] = []
            values: dict[str, Any] = {}
            if not _is_valid_mobile(existing.phone):
                changes.append("mobile")
                values["phone"] = row.mobile
            if existing.joining_date is None and row.joining_date is not None:
                changes.append("joining date")
                values["joining_date"] = row.joining_date
            if existing.department_id is None:
                changes.append("department")
                values["department"] = row.department
            if existing.designation_id is None and row.designation:
                changes.append("designation")
                values["designation"] = row.designation
            if not changes:
                result.unchanged.append(row)
                continue
            result.updates.append(EmployeeChange(row=row, employee=existing, fields=changes))
            if apply:
                old = {
                    key: getattr(existing, key)
                    for key in ("phone", "joining_date", "department_id", "designation_id")
                }
                department_id = existing.department_id
                if "department" in values:
                    department = _resolve_department(db, values["department"])
                    existing.department_id = department.id
                    department_id = department.id
                if "designation" in values:
                    designation = _resolve_designation(db, values["designation"], department_id)
                    existing.designation_id = designation.id if designation else None
                if "phone" in values:
                    existing.phone = values["phone"]
                if "joining_date" in values:
                    existing.joining_date = values["joining_date"]
                _audit(
                    db,
                    "update",
                    existing,
                    old={
                        key: (value.isoformat() if isinstance(value, date) else value)
                        for key, value in old.items()
                    },
                    new={
                        "employee_code": existing.employee_code,
                        **{
                            key: (value.isoformat() if isinstance(value, date) else value)
                            for key, value in values.items()
                            if key in {"phone", "joining_date"}
                        },
                        **({"department": values["department"]} if "department" in values else {}),
                        **({"designation": values["designation"]} if "designation" in values else {}),
                    },
                )
            continue

        name_matches = by_name.get(row.name_key, [])
        if len(name_matches) == 1 and name_counts[row.name_key] == 1:
            other = name_matches[0]
            result.skipped.append(
                (row, f'ID {row.code} not found; the name matches employee {other.employee_code}.')
            )
            continue

        result.creates.append(row)
        if apply:
            department = _resolve_department(db, row.department)
            designation = _resolve_designation(db, row.designation, department.id)
            employee = Employee(
                employee_code=row.code,
                full_name=row.name,
                department_id=department.id,
                designation_id=designation.id if designation else None,
                phone=row.mobile,
                joining_date=row.joining_date,
                status=row.status,
            )
            db.add(employee)
            db.flush()
            by_code[row.code.upper()] = employee
            by_name[row.name_key].append(employee)
            _audit(
                db,
                "create",
                employee,
                new={
                    "employee_code": row.code,
                    "full_name": row.name,
                    "phone": row.mobile,
                    "department": row.department,
                    "designation": row.designation,
                    "joining_date": row.joining_date.isoformat() if row.joining_date else None,
                },
            )

    if apply:
        db.commit()
    return result
