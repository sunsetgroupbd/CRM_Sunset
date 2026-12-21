"""Part D: Excel import, lead-fair CSV import and export."""

import io

from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app.models import AuditLog, CrmLead, CrmLeadAssignment, CrmLeadNote, CrmLeadStageHistory, Employee, ImportJob
from tests.test_crm import (
    _create_lead,
    _create_sales_user,
    _lookup_options,
    _role_id,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1/crm"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HEADER = ["Name", "Mobile", "Secondary Phone", "Email", "Area", "Lead Source", "Assigned SR", "Remarks"]


def _xlsx(rows, header=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(header or HEADER)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _upload(client, headers, content, path="imports/leads", filename="leads.xlsx", content_type=XLSX, **data):
    return client.post(
        f"{API}/{path}", headers=headers, data=data, files={"file": (filename, content, content_type)}
    )


def _fair_executive(client, db, headers, code="20260001", name="Fair Executive"):
    employee = client.post(
        "/api/v1/employees",
        headers=headers,
        json={"employee_code": code, "full_name": name, "phone": "01700000002"},
    )
    assert employee.status_code == 201, employee.text
    user = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "name": f"{name} Login",
            "email": f"{code}@example.com",
            "password": "TestPass123",
            "role_id": _role_id(db, "sales_executive"),
            "employee_id": employee.json()["id"],
        },
    )
    assert user.status_code == 201, user.text
    return employee.json(), user.json()


def test_excel_import_success_errors_skipped_and_error_download(client, db):
    headers = auth_headers(login(client))
    rep = _create_sales_user(db, "import.rep@example.com", "Import Rep")
    _create_lead(client, headers, name="Already Here", mobile="01711111111")
    content = _xlsx(
        [
            ["Good One", "01755555551", "01866666666", "good@example.com", "Dhanmondi", "Personal", "Import Rep", "Wants a flat"],  # row 2
            ["Same In File", "01755555551", "", "", "", "", "", ""],  # row 3 duplicate in file
            ["Bad Mobile", "12345", "", "", "", "", "", ""],  # row 4
            ["Unknown Area", "01755555552", "", "", "Mars Colony", "", "", ""],  # row 5
            ["Existing Dup", "01711111111", "", "", "", "", "", ""],  # row 6 duplicate of existing lead
            ["Bad Email", "01755555553", "", "not-an-email", "", "", "", ""],  # row 7
            ["Good Two", "01755555554", "", "", "", "", "", ""],  # row 8
        ]
    )
    result = _upload(client, headers, content, duplicate_mode="skip")
    assert result.status_code == 200, result.text
    body = result.json()
    assert (body["total"], body["success"], body["failed"], body["skipped"]) == (7, 2, 3, 2)

    good = db.scalar(select(CrmLead).where(CrmLead.mobile == "01755555551"))
    assert good.secondary_phone == "01866666666"
    assert good.assigned_sr_id == rep.id
    sources = {item["id"]: item["name"] for item in _lookup_options(client, headers)["lead-sources"]}
    assert sources[good.lead_source_id] == "Personal"
    assert db.scalar(select(CrmLeadNote.note).where(CrmLeadNote.lead_id == good.id)) == "Wants a flat"
    journey = db.scalars(select(CrmLeadStageHistory).where(CrmLeadStageHistory.lead_id == good.id)).all()
    assert [row.reason for row in journey] == ["import"]
    assignments = db.scalars(select(CrmLeadAssignment).where(CrmLeadAssignment.lead_id == good.id)).all()
    assert [(row.assignment_type, row.to_user_id) for row in assignments] == [("import", rep.id)]

    # Row without a source and no default: the source stays empty (it is not forced to Lead Fair).
    two = db.scalar(select(CrmLead).where(CrmLead.mobile == "01755555554"))
    assert two.lead_source_id is None

    history = client.get(f"{API}/imports/history", headers=headers).json()
    job = history["items"][0]
    assert (job["total_rows"], job["success_rows"], job["failed_rows"], job["skipped_rows"]) == (7, 2, 3, 2)

    errors = client.get(f"{API}/imports/{job['id']}/errors", headers=headers).json()
    by_row = {item["row_number"]: item for item in errors["items"]}
    assert sorted(by_row) == [3, 4, 5, 6, 7]
    assert by_row[3]["result"] == "Skipped" and "row 2" in by_row[3]["message"]
    assert by_row[4]["result"] == "Error" and "valid 11-digit" in by_row[4]["message"]
    assert "Unknown area: Mars Colony" in by_row[5]["message"]
    assert by_row[6]["result"] == "Skipped"
    assert "Email is not valid" in by_row[7]["message"]

    download = client.get(f"{API}/imports/{job['id']}/errors.xlsx", headers=headers)
    assert download.status_code == 200
    sheet = load_workbook(io.BytesIO(download.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0] == ("Row", "Result", "Problem")
    assert len(rows) == 1 + 5


def test_excel_duplicate_error_mode_and_default_source(client, db):
    headers = auth_headers(login(client))
    lookups = _lookup_options(client, headers)
    walk_in = next(item for item in lookups["lead-sources"] if item["name"] == "Walk-in")
    _create_lead(client, headers, name="Existing", mobile="01722222222")
    content = _xlsx(
        [
            ["Fresh", "01733333333", "", "", "", "", "", ""],
            ["Dup", "01722222222", "", "", "", "", "", ""],
            ["Own Source", "01733333334", "", "", "", "Referral", "", ""],
        ]
    )
    result = _upload(client, headers, content, duplicate_mode="error", source_id=walk_in["id"])
    body = result.json()
    assert (body["success"], body["failed"], body["skipped"]) == (2, 1, 0)
    names = {item["id"]: item["name"] for item in lookups["lead-sources"]}
    fresh = db.scalar(select(CrmLead).where(CrmLead.mobile == "01733333333"))
    own = db.scalar(select(CrmLead).where(CrmLead.mobile == "01733333334"))
    assert names[fresh.lead_source_id] == "Walk-in"  # default fills the blank
    assert names[own.lead_source_id] == "Referral"  # the row's own value wins
    job = db.scalar(select(ImportJob).order_by(ImportJob.created_at.desc()))
    assert job.status == "completed_with_errors"


def test_excel_preview_writes_nothing_and_defaults_are_validated(client, db):
    headers = auth_headers(login(client))
    content = _xlsx(
        [
            ["Fresh", "01744444441", "", "", "Atlantis", "", "", ""],
            ["Fresh Two", "01744444442", "", "", "", "", "", ""],
            ["Fresh Two Again", "01744444442", "", "", "", "", "", ""],
        ]
    )
    before = db.scalar(select(CrmLead.id).limit(1))
    preview = _upload(client, headers, content, path="imports/leads/preview", duplicate_mode="skip")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["rows"] == 3 and body["would_import"] == 1 and body["would_fail"] == 1 and body["would_skip"] == 1
    assert body["duplicate_in_file"] == 1
    assert body["unknown_lookups"] == [{"column": "Area", "value": "Atlantis", "rows": 1}]
    db.expire_all()
    assert db.scalar(select(CrmLead.id).limit(1)) == before
    assert db.scalar(select(ImportJob.id)) is None

    bad_default = _upload(client, headers, content, source_id="not-a-real-id")
    assert bad_default.status_code == 422
    assert "lead source" in bad_default.json()["detail"]
    bad_user = _upload(client, headers, content, assign_user_id="nobody")
    assert bad_user.status_code == 422
    bad_mode = _upload(client, headers, content, duplicate_mode="maybe")
    assert bad_mode.status_code == 422


def test_excel_requires_name_and_mobile_columns_and_permission(client, db):
    headers = auth_headers(login(client))
    missing = _upload(client, headers, _xlsx([["x"]], header=["Name"]))
    assert missing.status_code == 422
    assert "Mobile" in missing.json()["detail"]
    wrong_type = _upload(client, headers, b"hello", filename="leads.txt", content_type="text/plain")
    assert wrong_type.status_code == 422

    _create_sales_user(db, "plain.sales@example.com", "Plain Sales")
    plain = _user_token(client, "plain.sales@example.com")
    assert client.get(f"{API}/imports/template", headers=plain).status_code == 403
    assert _upload(client, plain, _xlsx([])).status_code == 403
    template = client.get(f"{API}/imports/template", headers=headers)
    assert template.status_code == 200
    rows = list(load_workbook(io.BytesIO(template.content)).active.iter_rows(values_only=True))
    assert rows[0][0] == "Name" and rows[0][1] == "Mobile" and len(rows) == 2


def test_example_row_in_template_is_skipped(client, db):
    headers = auth_headers(login(client))
    template = client.get(f"{API}/imports/template", headers=headers).content
    result = _upload(client, headers, template)
    body = result.json()
    assert body["success"] == 0 and body["skipped"] == 1


def test_fair_csv_assigns_by_filename_executive(client, db):
    headers = auth_headers(login(client))
    _, user = _fair_executive(client, db, headers)
    csv_bytes = b"Name,Mobile\nFair One,01766666661\nFair Two,01766666662\n"

    preview = client.post(
        f"{API}/imports/fair/preview", headers=headers, files={"file": ("20260001_lead-fair.csv", csv_bytes, "text/csv")}
    )
    assert preview.status_code == 200, preview.text
    info = preview.json()
    assert info["filename"] == "20260001_lead-fair.csv"
    assert info["executive_code"] == "20260001" and info["executive_name"] == "Fair Executive"
    assert info["rows"] == 2 and info["duplicate_rows"] == 0

    done = client.post(
        f"{API}/imports/fair", headers=headers, files={"file": ("20260001_fair.csv", csv_bytes, "text/csv")}
    )
    assert done.status_code == 200, done.text
    assert done.json()["success"] == 2
    sources = {item["id"]: item["name"] for item in _lookup_options(client, headers)["lead-sources"]}
    for mobile in ("01766666661", "01766666662"):
        lead = db.scalar(select(CrmLead).where(CrmLead.mobile == mobile))
        assert lead.assigned_sr_id == user["id"]
        assert sources[lead.lead_source_id] == "Lead Fair"
        kinds = db.scalars(select(CrmLeadAssignment.assignment_type).where(CrmLeadAssignment.lead_id == lead.id)).all()
        assert kinds == ["import"]
    job = client.get(f"{API}/imports/history", headers=headers).json()["items"][0]
    assert job["import_type"] == "crm_leads_fair_csv"


def test_fair_csv_honours_source_column_and_duplicates(client, db):
    headers = auth_headers(login(client))
    _, user = _fair_executive(client, db, headers)
    _create_lead(client, headers, name="Taken", mobile="01766666669")
    csv_bytes = (
        b"Name,Mobile,Source\n"
        b"Column Source,01766666671,Referral\n"
        b"Blank Source,01766666672,\n"
        b"Taken Again,01766666669,\n"
        b"File Twin,01766666671,\n"
    )
    preview = client.post(
        f"{API}/imports/fair/preview", headers=headers, files={"file": ("20260001_x.csv", csv_bytes, "text/csv")}
    ).json()
    assert preview["duplicate_existing"] == 1 and preview["duplicate_in_file"] == 1 and preview["duplicate_rows"] == 2
    done = client.post(
        f"{API}/imports/fair",
        headers=headers,
        data={"duplicate_mode": "skip"},
        files={"file": ("20260001_x.csv", csv_bytes, "text/csv")},
    ).json()
    assert (done["success"], done["failed"], done["skipped"]) == (2, 0, 2)
    sources = {item["id"]: item["name"] for item in _lookup_options(client, headers)["lead-sources"]}
    one = db.scalar(select(CrmLead).where(CrmLead.mobile == "01766666671"))
    two = db.scalar(select(CrmLead).where(CrmLead.mobile == "01766666672"))
    assert sources[one.lead_source_id] == "Referral"
    assert sources[two.lead_source_id] == "Lead Fair"
    assert one.assigned_sr_id == user["id"]


def test_fair_csv_rejects_unknown_inactive_and_badly_named_files(client, db):
    headers = auth_headers(login(client))
    employee, _ = _fair_executive(client, db, headers)
    csv_bytes = b"Name,Mobile\nA Lead,01766666681\n"

    unknown = client.post(f"{API}/imports/fair", headers=headers, files={"file": ("99999999_x.csv", csv_bytes, "text/csv")})
    assert unknown.status_code == 422
    assert "99999999" in unknown.json()["detail"]
    assert client.post(
        f"{API}/imports/fair/preview", headers=headers, files={"file": ("99999999_x.csv", csv_bytes, "text/csv")}
    ).status_code == 422

    row = db.get(Employee, employee["id"])
    row.status = "inactive"
    db.commit()
    inactive = client.post(f"{API}/imports/fair", headers=headers, files={"file": ("20260001_x.csv", csv_bytes, "text/csv")})
    assert inactive.status_code == 422
    assert "20260001" in inactive.json()["detail"] and "not active" in inactive.json()["detail"]

    no_code = client.post(f"{API}/imports/fair", headers=headers, files={"file": ("leadfair.csv", csv_bytes, "text/csv")})
    assert no_code.status_code == 422 and "Job ID" in no_code.json()["detail"]
    not_csv = client.post(
        f"{API}/imports/fair", headers=headers, files={"file": ("20260001_x.xlsx", _xlsx([]), XLSX)}
    )
    assert not_csv.status_code == 422
    assert db.scalar(select(CrmLead.id).where(CrmLead.mobile == "01766666681")) is None


def test_export_respects_scope_filters_and_is_audited(client, db):
    admin = auth_headers(login(client))
    rep = _create_sales_user(db, "export.rep@example.com", "Export Rep")
    rep_headers = _user_token(client, "export.rep@example.com")
    mine = _create_lead(client, admin, name="Mine Lead", mobile="01788880001", assigned_sr_id=rep.id)
    _create_lead(client, admin, name="Other Lead", mobile="01788880002")

    def names(response):
        sheet = load_workbook(io.BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        return {row[2] for row in rows[1:]}

    everyone = client.get(f"{API}/leads/export", headers=admin)
    assert names(everyone) == {"Mine Lead", "Other Lead"}
    scoped = client.get(f"{API}/leads/export", headers=rep_headers)
    assert names(scoped) == {"Mine Lead"}
    filtered = client.get(f"{API}/leads/export", headers=admin, params={"search": "Other"})
    assert names(filtered) == {"Other Lead"}
    by_sr = client.get(f"{API}/leads/export", headers=admin, params={"sr_id": rep.id})
    assert names(by_sr) == {"Mine Lead"}
    assert mine["id"]
    audits = db.scalars(select(AuditLog).where(AuditLog.action == "export", AuditLog.entity_type == "crm_lead")).all()
    assert len(audits) >= 4


def test_fair_csv_takes_the_lead_category_from_the_file_name(client, db):
    from app.models import CrmLeadCategory

    headers = auth_headers(login(client))
    _employee, user = _fair_executive(client, db, headers, code="20269901")
    hot = db.scalar(select(CrmLeadCategory).where(CrmLeadCategory.name == "Hot"))
    warm = db.scalar(select(CrmLeadCategory).where(CrmLeadCategory.name == "Warm"))
    csv_bytes = b"Name,Mobile\nHot One,01766600001\nHot Two,01766600002\n"

    preview = client.post(
        f"{API}/imports/fair/preview", headers=headers, files={"file": ("20269901_hot.csv", csv_bytes, "text/csv")}
    )
    assert preview.status_code == 200, preview.text
    assert (preview.json()["category_name"], preview.json()["category_from_file_name"]) == ("Hot", True)

    # The file name beats the category picked on the page; the Job ID is matched case-insensitively too.
    done = client.post(
        f"{API}/imports/fair",
        headers=headers,
        data={"category_id": warm.id},
        files={"file": ("20269901_Hot.csv", csv_bytes, "text/csv")},
    )
    assert done.status_code == 200, done.text
    leads = db.scalars(select(CrmLead).where(CrmLead.mobile.in_(["01766600001", "01766600002"]))).all()
    assert len(leads) == 2
    assert {lead.lead_category_id for lead in leads} == {hot.id}
    assert {lead.assigned_sr_id for lead in leads} == {user["id"]}

    # A name without a category keeps the page's choice, and a Category column wins for its row.
    mixed = b"Name,Mobile,Category\nColumn Cold,01766600003,Cold\nNo Column,01766600004,\n"
    client.post(
        f"{API}/imports/fair",
        headers=headers,
        data={"category_id": warm.id},
        files={"file": ("20269901_dhaka-fair.csv", mixed, "text/csv")},
    )
    by_mobile = {lead.mobile: lead for lead in db.scalars(select(CrmLead).where(CrmLead.mobile.in_(["01766600003", "01766600004"])))}
    cold = db.scalar(select(CrmLeadCategory).where(CrmLeadCategory.name == "Cold"))
    assert by_mobile["01766600003"].lead_category_id == cold.id
    assert by_mobile["01766600004"].lead_category_id == warm.id


def test_fair_csv_category_name_ignores_spaces_and_hyphens(client, db):
    from app.models import CrmLeadCategory

    headers = auth_headers(login(client))
    _fair_executive(client, db, headers, code="20269902")
    high = CrmLeadCategory(name="High Potential", is_active=True, sort_order=0)
    db.add(high)
    db.commit()
    csv_bytes = b"Name,Mobile\nHigh One,01766600011\n"
    for name in ("20269902_High Potential.csv", "20269902_high-potential.csv", "20269902_HighPotential.csv"):
        preview = client.post(f"{API}/imports/fair/preview", headers=headers, files={"file": (name, csv_bytes, "text/csv")})
        assert preview.status_code == 200, preview.text
        assert preview.json()["category_name"] == "High Potential", name
