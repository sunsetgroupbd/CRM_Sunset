from sqlalchemy import func, select

from app.core.permissions import get_permissions
from app.models import (
    ApprovalRequest,
    ApprovalWorkflow,
    DocumentSequence,
    Module,
    PermissionGroup,
    PrintTemplate,
    Role,
    RolePermission,
    SmsTemplate,
    User,
)


def test_seed_data_is_present(db):
    assert db.scalar(select(func.count(Role.id))) == 7
    assert db.scalar(select(func.count(PermissionGroup.id))) == 15
    assert db.scalar(select(func.count(Module.id))) == 2
    assert db.scalar(select(func.count(DocumentSequence.id))) == 2
    assert db.scalar(select(func.count(SmsTemplate.id))) == 9
    assert db.scalar(select(func.count(PrintTemplate.id))) == 0
    assert db.scalar(select(func.count(ApprovalWorkflow.id))) == 0

    admin = db.scalar(select(User).where(User.email == "admin@example.com"))
    assert admin is not None
    assert admin.role.slug == "super_admin"
    permissions = get_permissions(db, admin.role_id)
    assert all(flags["view_all"] and flags["edit"] and flags["delete"] for flags in permissions.values())

    crm_user = db.scalar(select(Role).where(Role.slug == "crm_user"))
    crm_user_permissions = get_permissions(db, crm_user.id)
    assert crm_user_permissions["crm"]["edit"] is True
    assert crm_user_permissions["crm"]["view_all"] is False
    assert crm_user_permissions["accounts"]["view"] is False


def test_seed_is_idempotent(db):
    from app.seed import seed

    first = db.scalar(select(func.count(RolePermission.id)))
    seed(db)
    assert db.scalar(select(func.count(RolePermission.id))) == first
    assert db.scalar(select(func.count(User.id))) == 1


def test_seed_removes_unused_non_crm_setup_from_older_installs(db):
    from app.seed import seed

    old_role = Role(name="Viewer", slug="viewer", description="old")
    old_group = PermissionGroup(code="billing", name="Billing", module="billing", sort_order=80)
    old_module = Module(code="billing", name="Billing", description="old", is_enabled=False, sort_order=70)
    db.add_all([old_role, old_group, old_module])
    db.commit()
    seed(db)
    db.expire_all()
    assert db.scalar(select(Role.id).where(Role.slug == "viewer")) is None
    assert db.scalar(select(PermissionGroup.id).where(PermissionGroup.code == "billing")) is None
    assert db.scalar(select(Module.id).where(Module.code == "billing")) is None


def test_seed_removes_unused_old_deal_negotiation_workflow(db):
    from app.seed import seed

    old = ApprovalWorkflow(
        name="Deal Negotiation",
        document_type="deal_negotiation",
        description="Old workflow",
        is_active=True,
    )
    db.add(old)
    db.commit()
    seed(db)
    db.expire_all()
    assert db.scalar(select(ApprovalWorkflow.id).where(ApprovalWorkflow.document_type == "deal_negotiation")) is None
    # A workflow still referenced by an approval request is kept.
    workflow = ApprovalWorkflow(
        name="Deal Negotiation",
        document_type="deal_negotiation",
        description="Referenced workflow",
        is_active=True,
    )
    db.add(workflow)
    db.flush()
    admin = db.scalar(select(User).where(User.email == "admin@example.com"))
    db.add(
        ApprovalRequest(
            workflow_id=workflow.id,
            document_type="deal_negotiation",
            document_id="old-request",
            submitted_by=admin.id,
        )
    )
    db.commit()
    seed(db)
    db.expire_all()
    assert db.scalar(select(ApprovalWorkflow.id).where(ApprovalWorkflow.document_type == "deal_negotiation")) == workflow.id
