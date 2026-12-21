"""Employee JSON import: validation, matching by ID and name, filling missing details."""

import io
import json
from datetime import date

from sqlalchemy import select

from app.employee_import import main as import_main
from app.models import Department, Designation, Employee
from app.services.employee_import import import_employees, normalize_mobile, parse_employees


def _payload(*employees):
    return {
        "company": "Sunset Kuakat Hotel & Resort Ltd.",
        "department": "Sales",
        "employees": list(employees),
    }


def _row(sl, code, name, sim, designation="Asst.Manager (Sales & Marketing)", joining="1-Jan-2024", status="Active"):
    return {
        "sl": sl,
        "name": name,
        "id": code,
        "designation": designation,
        "joining_date": joining,
        "corporate_sim": sim,
        "status": status,
        "department": "Sales",
    }


def test_employee_json_validation_requires_a_valid_mobile_and_cleans_corporate_sim():
    assert normalize_mobile("1332508958") == "01332508958"
    assert normalize_mobile("1325074534/0131336235") == "01325074534"
    assert normalize_mobile("8801712345678") == "01712345678"
    assert normalize_mobile("12345") is None
    assert normalize_mobile("") is None

    payload = _payload(
        _row(1, "20240057", "Abu Jafar", "1332508958", "Asst.Manager (Sales & Marketing)"),
        _row(2, "20240075", "Rabika Mahjabin Mawshi", "1325074534/0131336235", "Asst.Manager(Sales & Marketing)"),
        _row(3, "20240058", "No Mobile", ""),
        _row(4, "20240059", "Bad Date", "1332508959", joining="not-a-date"),
        _row(5, "20240060", "Odd Status", "1332508960", status="Retired"),
        _row(6, "20240057", "Duplicate Id", "1332508961"),
    )
    rows, errors = parse_employees(payload)
    assert [row.code for row in rows] == ["20240075"]
    assert [row.mobile for row in rows] == ["01325074534"]
    assert rows[0].designation == "Assistant Manager (Sales & Marketing)"
    assert rows[0].joining_date == date(2024, 1, 1)
    assert rows[0].status == "active"
    by_code = {error.code: error.message for error in errors}
    assert sorted(by_code) == ["20240057", "20240058", "20240059", "20240060"]
    assert "duplicate ID" in by_code["20240057"]
    assert "mobile number is required" in by_code["20240058"]
    assert "joining date" in by_code["20240059"]
    assert "status" in by_code["20240060"]


def test_import_dry_run_creates_and_fills_only_missing_details_then_apply_is_idempotent(db):
    department = Department(name="Sales", code="SALES")
    designation = Designation(name="Manager (Sales & Marketing)", code="MANAGER_SM")
    db.add_all([department, designation])
    db.flush()
    designation.department_id = department.id
    existing = Employee(employee_code="20240062", full_name="Mariam Khanam", status="active")
    complete = Employee(
        employee_code="20240099",
        full_name="Complete Person",
        phone="01711111111",
        joining_date=date(2020, 5, 1),
        department_id=department.id,
        designation_id=designation.id,
        status="active",
    )
    mismatch = Employee(employee_code="20240066", full_name="Correct Name", phone="01722222222", status="active")
    by_name = Employee(employee_code="20249999", full_name="Name Match Person", phone="01733333333", status="active")
    db.add_all([existing, complete, mismatch, by_name])
    db.commit()

    payload = _payload(
        _row(1, "20240062", "Mariam Khanam", "1332508943", "Deputy Manager (Sales & Marketing)", "24-Nov-2024"),
        _row(2, "20240099", "Complete Person", "1332508959", "Manager (Sales & Marketing)"),
        _row(3, "20240057", "Abu Jafar", "1332508958", "Asst.Manager (Sales & Marketing)"),
        _row(4, "20240100", "No Mobile", ""),
        _row(5, "20240066", "Different Name", "1332508960"),
        _row(6, "20240101", "Name Match Person", "1332508961"),
    )
    dry = import_employees(db, payload, apply=False)
    assert (dry.total, dry.valid, len(dry.errors)) == (6, 5, 1)
    assert [row.code for row in dry.creates] == ["20240057"]
    assert [(change.row.code, change.fields) for change in dry.updates] == [
        ("20240062", ["mobile", "joining date", "department", "designation"])
    ]
    assert [row.code for row in dry.unchanged] == ["20240099"]
    assert sorted(row.code for row, _ in dry.skipped) == ["20240066", "20240101"]
    assert "name matches employee 20249999" in dry.skipped[1][1]
    db.expire_all()
    assert db.scalar(select(Employee).where(Employee.employee_code == "20240057")) is None
    assert db.get(Employee, existing.id).phone is None
    assert len(db.scalars(select(Department)).all()) == 1
    assert len(db.scalars(select(Designation)).all()) == 1

    applied = import_employees(db, payload, apply=True)
    assert applied.applied is True
    db.expire_all()
    created = db.scalar(select(Employee).where(Employee.employee_code == "20240057"))
    assert created is not None
    assert created.full_name == "Abu Jafar"
    assert created.phone == "01332508958"
    assert created.status == "active"
    assert created.joining_date == date(2024, 1, 1)
    department = db.get(Department, created.department_id)
    designation = db.get(Designation, created.designation_id)
    assert department.name == "Sales" and department.code == "SALES"
    assert designation.name == "Assistant Manager (Sales & Marketing)"

    filled = db.get(Employee, existing.id)
    assert filled.phone == "01332508943"
    assert filled.joining_date == date(2024, 11, 24)
    assert filled.department_id == department.id
    assert db.get(Designation, filled.designation_id).name == "Deputy Manager (Sales & Marketing)"
    kept = db.get(Employee, complete.id)
    assert kept.phone == "01711111111"
    assert db.get(Employee, mismatch.id).full_name == "Correct Name"
    assert db.get(Employee, mismatch.id).phone == "01722222222"

    again = import_employees(db, payload, apply=True)
    assert again.creates == [] and again.updates == []
    assert sorted(row.code for row in again.unchanged) == ["20240057", "20240062", "20240099"]
    assert len(db.scalars(select(Department)).all()) == 1
    assert len(db.scalars(select(Designation)).all()) == 3


def test_employee_import_cli_dry_run_then_apply(db, tmp_path, capsys):
    path = tmp_path / "employees.json"
    path.write_text(
        json.dumps(
            _payload(
                _row(1, "20240057", "Abu Jafar", "1332508958"),
                _row(2, "20240058", "Missing Mobile", ""),
            )
        ),
        encoding="utf-8",
    )
    dry_out = io.StringIO()
    assert import_main([str(path)], stdout=dry_out) == 0
    dry_text = dry_out.getvalue()
    assert "Checked 2 row(s): 1 valid, 1 invalid." in dry_text
    assert "Would add 1 new employee(s):" in dry_text
    assert "Nothing was saved" in dry_text
    db.expire_all()
    assert db.scalar(select(Employee).where(Employee.employee_code == "20240057")) is None

    apply_out = io.StringIO()
    assert import_main([str(path), "--apply"], stdout=apply_out) == 0
    apply_text = apply_out.getvalue()
    assert "Added 1 new employee(s):" in apply_text
    assert "Nothing was saved" not in apply_text
    db.expire_all()
    created = db.scalar(select(Employee).where(Employee.employee_code == "20240057"))
    assert created is not None and created.phone == "01332508958"
    assert db.scalar(select(Employee).where(Employee.employee_code == "20240058")) is None

    assert import_main([str(tmp_path / "missing.json")], stdout=io.StringIO()) == 1
