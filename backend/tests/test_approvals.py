from app.models import ApprovalWorkflow
from tests.conftest import auth_headers, create_user_with_permissions, login


def _approval_users(db):
    approver_role_flags = {"approvals": (True, True, True, True)}
    user1 = create_user_with_permissions(
        db, "approver1@example.com", "Approver One", approver_role_flags, role_slug="approver_one"
    )
    user2 = create_user_with_permissions(
        db, "approver2@example.com", "Approver Two", approver_role_flags, role_slug="approver_two"
    )
    return user1, user2


def _create_workflow(client, headers, steps, document_type="unit_test_requisition", name="Test Approval"):
    response = client.post(
        "/api/v1/approvals/workflows",
        headers=headers,
        json={
            "name": name,
            "document_type": document_type,
            "description": "Test workflow",
            "is_active": True,
            "steps": steps,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_two_layer_approval_approve_and_reject(client, db):
    user1, user2 = _approval_users(db)
    admin_headers = auth_headers(login(client))
    workflow = _create_workflow(
        client,
        admin_headers,
        [
            {"layer": 1, "name": "Manager", "approver_user_id": user1.id},
            {"layer": 2, "name": "Finance", "approver_role_id": user2.role_id},
        ],
    )

    submitted = client.post(
        "/api/v1/approvals/requests",
        headers=admin_headers,
        json={
            "document_type": "unit_test_requisition",
            "document_id": "doc-100",
            "document_number": "REQ-000100",
            "notes": "Demo requisition",
        },
    )
    assert submitted.status_code == 201, submitted.text
    request_id = submitted.json()["id"]
    assert submitted.json()["status"] == "pending"
    assert submitted.json()["current_layer"] == 1

    wrong_layer = client.post(
        f"/api/v1/approvals/requests/{request_id}/action",
        headers=auth_headers(login(client, "approver2@example.com", "TestPass123")),
        json={"action": "approve"},
    )
    assert wrong_layer.status_code == 403

    headers1 = auth_headers(login(client, "approver1@example.com", "TestPass123"))
    first = client.post(
        f"/api/v1/approvals/requests/{request_id}/action",
        headers=headers1,
        json={"action": "approve", "comment": "Checked"},
    )
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending"
    assert first.json()["current_layer"] == 2
    assert len(first.json()["actions"]) == 1

    headers2 = auth_headers(login(client, "approver2@example.com", "TestPass123"))
    second = client.post(
        f"/api/v1/approvals/requests/{request_id}/action",
        headers=headers2,
        json={"action": "approve", "comment": "Approved"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "approved"
    assert len(second.json()["actions"]) == 2

    # Rejection ends the request at the current layer.
    rejected_submit = client.post(
        "/api/v1/approvals/requests",
        headers=admin_headers,
        json={"document_type": "unit_test_requisition", "document_id": "doc-101"},
    )
    rejected_id = rejected_submit.json()["id"]
    rejected = client.post(
        f"/api/v1/approvals/requests/{rejected_id}/action",
        headers=headers1,
        json={"action": "reject", "comment": "Missing documents"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["actions"][0]["action"] == "rejected"


def test_auto_approve_when_no_steps(client, db):
    admin_headers = auth_headers(login(client))
    _create_workflow(
        client,
        admin_headers,
        [],
        document_type="unit_test_purchase",
        name="Auto approval",
    )
    submitted = client.post(
        "/api/v1/approvals/requests",
        headers=admin_headers,
        json={"document_type": "unit_test_purchase", "document_id": "po-1", "document_number": "PO-000001"},
    )
    assert submitted.status_code == 201
    body = submitted.json()
    assert body["status"] == "approved"
    assert body["current_layer"] == 0
    assert body["actions"][0]["action"] == "auto_approved"


def test_inactive_workflow_auto_approves(client, db):
    admin_headers = auth_headers(login(client))
    workflow = _create_workflow(client, admin_headers, [], document_type="unit_test_voucher", name="Voucher flow")
    workflow_row = db.query(ApprovalWorkflow).filter_by(id=workflow["id"]).one()
    workflow_row.is_active = False
    db.commit()

    submitted = client.post(
        "/api/v1/approvals/requests",
        headers=admin_headers,
        json={"document_type": "unit_test_voucher", "document_id": "v-1"},
    )
    assert submitted.status_code == 201
    assert submitted.json()["status"] == "approved"


def test_approval_workflow_validation(client, db):
    admin_headers = auth_headers(login(client))
    bad = client.post(
        "/api/v1/approvals/workflows",
        headers=admin_headers,
        json={
            "name": "Bad flow",
            "document_type": "unit_test_flow",
            "steps": [{"layer": 1, "name": "No approver"}],
        },
    )
    assert bad.status_code == 422
    assert "approver" in bad.json()["detail"].lower()
