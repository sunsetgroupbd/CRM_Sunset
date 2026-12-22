from sqlalchemy import func, select

from app.core.permissions import get_permissions
from app.models import (
    ApprovalWorkflow,
    CrmCampaign,
    CrmFbLead,
    CrmLead,
    CrmLeadSource,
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
    assert db.scalar(select(func.count(ApprovalWorkflow.id))) == 1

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


def test_seed_renames_old_default_campaign(db):
    from app.seed import seed

    campaign = db.scalar(select(CrmCampaign).where(CrmCampaign.name == "Fair campaign name"))
    assert campaign is not None
    campaign.name = "Facebook Lead Form"
    campaign_id = campaign.id
    db.commit()
    seed(db)
    db.expire_all()
    assert db.get(CrmCampaign, campaign_id).name == "Fair campaign name"
    assert db.scalar(select(func.count(CrmCampaign.id)).where(CrmCampaign.name == "Facebook Lead Form")) == 0


def test_seed_renames_named_variant_campaign(db):
    from app.seed import seed

    campaign = db.scalar(select(CrmCampaign).where(CrmCampaign.name == "Fair campaign name"))
    campaign.name = "Fair Campaign"
    campaign_id = campaign.id
    db.commit()
    seed(db)
    db.expire_all()
    assert db.get(CrmCampaign, campaign_id).name == "Fair campaign name"
    assert db.scalar(select(func.count(CrmCampaign.id))) == 1


def test_seed_merges_old_campaign_into_canonical_campaign(db):
    from app.seed import seed

    canonical = db.scalar(select(CrmCampaign).where(CrmCampaign.name == "Fair campaign name"))
    lead_source = db.scalar(select(CrmLeadSource).where(CrmLeadSource.name == "Lead Fair"))
    old = CrmCampaign(name="  facebook lead form  ", sort_order=999)
    db.add(old)
    db.flush()
    shimanto = CrmCampaign(name="Shimanto", source_id=lead_source.id, sort_order=0)
    db.add(shimanto)
    db.flush()
    lead = CrmLead(
        lead_code="L900001",
        name="Old Campaign Lead",
        mobile="01700000001",
        campaign_id=old.id,
    )
    fb_lead = CrmFbLead(
        external_id="fb-old-campaign",
        name="Old FB Lead",
        campaign_id=shimanto.id,
    )
    db.add_all([lead, fb_lead])
    db.flush()
    old_id, shimanto_id, lead_id, fb_lead_id = old.id, shimanto.id, lead.id, fb_lead.id
    db.commit()

    seed(db)
    db.expire_all()
    canonical_id = canonical.id
    campaign = db.get(CrmCampaign, shimanto_id)
    assert campaign is not None
    assert campaign.name == "Fair campaign name"
    assert db.get(CrmCampaign, canonical_id) is None
    assert db.get(CrmCampaign, old_id) is None
    assert db.scalar(select(func.count(CrmCampaign.id)).where(CrmCampaign.name == "Fair campaign name")) == 1
    assert campaign.source_id == lead_source.id
    assert campaign.sort_order == 0
    assert db.get(CrmLead, lead_id).campaign_id == campaign.id
    assert db.get(CrmFbLead, fb_lead_id).campaign_id == campaign.id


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
