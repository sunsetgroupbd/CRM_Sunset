"""Idempotent Phase 0 seed.

Run after migrations:
    python -m app.seed

The admin account is created only from ADMIN_EMAIL / ADMIN_PASSWORD. No password
is ever hardcoded in the repository.
"""

from datetime import date

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models import (
    ApprovalRequest,
    ApprovalWorkflow,
    CrmArea,
    CrmCampaign,
    CrmCommunicationStatus,
    CrmDealNegotiation,
    CrmFbLead,
    CrmLead,
    CrmLeadActivity,
    CrmLeadCategory,
    CrmLeadRequirement,
    CrmLeadSource,
    CrmLeadStage,
    CrmOffer,
    CrmPriceRange,
    CrmProfession,
    CrmProjectLookup,
    CrmRequirementType,
    CrmSetting,
    CrmTaskType,
    CrmVisitPlace,
    CrmVisitStatus,
    FinancialYear,
    Module,
    Notification,
    PermissionGroup,
    PrintTemplate,
    Role,
    RolePermission,
    Setting,
    SmsTemplate,
    User,
    DocumentSequence,
)

PERMISSION_GROUPS = [
    ("crm", "CRM", "crm", 10),
    ("crm_config", "CRM Configuration", "crm", 20),
    ("crm_reports", "CRM Reports", "crm", 30),
    ("crm_sold", "CRM Mark as Sold", "crm", 32),
    ("crm_import", "CRM Import", "crm", 34),
    ("crm_facebook", "CRM Facebook Inbox", "crm", 36),
    ("accounts", "Financial Years", "settings", 70),
    ("hrm", "Employees", "settings", 90),
    ("settings", "Settings", "settings", 110),
    ("user_management", "User Management", "settings", 120),
    ("roles_permissions", "Roles & Permissions", "settings", 130),
    ("approvals", "Approvals", "settings", 140),
    ("audit_logs", "Audit Log", "settings", 150),
    ("integrations", "Integrations", "settings", 160),
    ("import_jobs", "Import Jobs", "settings", 170),
]

ROLES = [
    ("Super Admin", "super_admin", "Full access to every module and setting."),
    ("Admin", "admin", "Day-to-day administration."),
    ("CRM Admin", "crm_admin", "Manages CRM configuration, leads and CRM reports."),
    ("CRM User", "crm_user", "Works on assigned leads and follow-ups."),
    ("Sales Executive", "sales_executive", "Works on assigned leads and visits."),
    ("Team Leader", "team_leader", "Leads a CRM sales team and sees the team's leads."),
    ("Customer Representative", "customer_representative", "Handles assigned customer representation leads."),
]

MODULES = [
    ("dashboard", "Dashboard", "CRM overview.", True, 10),
    ("crm", "CRM", "Leads, follow-ups, visits and customers.", True, 20),
]

SETTINGS = [
    ("company_name", "Sunset CRM", "general", "Company display name"),
    ("company_short_name", "Sunset", "general", "Short brand name"),
    ("company_address", "Dhaka, Bangladesh", "general", "Company address"),
    ("company_phone", "01XXXXXXXXX", "general", "Company phone"),
    ("company_email", "info@example.com", "general", "Company email"),
    ("currency", "BDT", "general", "Currency code"),
    ("currency_symbol", "৳", "general", "Currency symbol"),
    ("timezone", "Asia/Dhaka", "general", "Company timezone"),
    ("date_format", "d MMM yyyy", "general", "Display date format"),
    ("financial_year_start", "July", "general", "Financial year start month"),
    ("sms_enabled", False, "integrations", "SMS gateway connected"),
    ("facebook_enabled", False, "integrations", "Facebook Lead Ads connected"),
    ("email_enabled", False, "integrations", "SMTP email connected"),
    ("login_throttle_attempts", 5, "security", "Failed logins before a temporary lock"),
]

SEQUENCES = [
    ("lead", "L", 6, "yearly", "CRM lead code"),
    ("customer", "CUS-", 6, "yearly", "CRM customer code"),
]

SMS_TEMPLATES = [
    ("Booking Confirmation", "booking", "Dear {customer_name}, your booking {booking_no} is confirmed. Thank you, {company_name}."),
    ("Payment Received", "payment", "Dear {customer_name}, we received BDT {amount} on {date}. Thank you, {company_name}."),
    ("Payment Reminder", "due", "Dear {customer_name}, BDT {amount} is due on {date} for {booking_no}. Please contact us. {company_name}."),
    ("Welcome Message", "welcome", "Welcome {customer_name}. Thank you for choosing {company_name}. We are happy to help you."),
    ("Birthday Wish", "birthday", "Dear {customer_name}, happy birthday from everyone at {company_name}!"),
    ("Anniversary Wish", "anniversary", "Dear {customer_name}, happy anniversary from {company_name}!"),
    ("Eid Greeting", "eid", "Dear {customer_name}, Eid Mubarak! Warm wishes from everyone at {company_name}."),
    ("Project Update", "project_update", "Dear {customer_name}, here is the latest update on {project_name}. Please contact {company_name} to know more."),
    ("Visit Invitation", "visit_invitation", "Dear {customer_name}, you are invited to visit {project_name} on {date}. Please call us to confirm. {company_name}."),
]

PRINT_TEMPLATES: list[tuple[str, str, str]] = []

WORKFLOWS = [
    ("Deal Negotiation", "deal_negotiation", "Approval layers for negotiated deals."),
]

# role slug -> group code -> (view_all, view, edit, delete)
ALL = (True, True, True, True)
VIEW = (False, True, False, False)
EDIT = (False, True, True, False)

MATRIX = {
    "super_admin": {code: ALL for code, *_ in PERMISSION_GROUPS},
    "admin": {code: ALL for code, *_ in PERMISSION_GROUPS},
    "crm_admin": {
        "crm": ALL,
        "crm_config": ALL,
        "crm_reports": ALL,
        "crm_sold": ALL,
        "crm_import": ALL,
        "crm_facebook": ALL,
        "settings": VIEW,
        "user_management": VIEW,
        "approvals": EDIT,
    },
    "crm_user": {
        "crm": EDIT,
        "crm_config": VIEW,
        "crm_reports": VIEW,
    },
    "sales_executive": {
        "crm": EDIT,
        "crm_config": VIEW,
        "crm_reports": VIEW,
    },
    "team_leader": {
        "crm": EDIT,
        "crm_config": VIEW,
        "crm_reports": VIEW,
        "crm_sold": EDIT,
        "crm_import": EDIT,
    },
    "customer_representative": {
        "crm": EDIT,
        "crm_config": VIEW,
        "crm_reports": VIEW,
    },
}

# The 17 lead stages in the order and with the probabilities (%) from the brief.
CRM_LEAD_STAGES = [
    ("New Assignment", 5),
    ("New Lead", 10),
    ("Not Interested", 0),
    ("Not Received", 5),
    ("Cancel", 0),
    ("Hold", 10),
    ("EMI", 60),
    ("Booking", 80),
    ("Token", 70),
    ("High Potential", 75),
    ("Potential", 50),
    ("Follow Up", 30),
    ("EXCHANGE", 40),
    ("Sold", 100),
    ("Interested", 40),
    ("Token Lead", 65),
    ("Registration & Handover", 100),
]

# Default position in the sales funnel report (an editable assumption).
# Stages not listed here are outside the funnel (funnel_order stays empty).
CRM_FUNNEL_ORDER = {
    "New Assignment": 1,
    "New Lead": 2,
    "Follow Up": 3,
    "Interested": 4,
    "Potential": 5,
    "High Potential": 6,
    "Token Lead": 7,
    "Token": 8,
    "Booking": 9,
    "Sold": 10,
    "Registration & Handover": 11,
}

# 20 communication statuses from the brief. Only five map to a stage by default.
CRM_COMMUNICATION_STATUSES = [
    ("Call Received", None),
    ("Call Not Received", None),
    ("Busy", None),
    ("Switched Off", None),
    ("Wrong Number", None),
    ("Interested", "Interested"),
    ("Not Interested", "Not Interested"),
    ("Call Back Later", None),
    ("Visit Scheduled", "Follow Up"),
    ("Visit Done", None),
    ("Meeting Fixed", None),
    ("Price Negotiation", None),
    ("Token Money", "Token"),
    ("Booking Done", "Booking"),
    ("WhatsApp Sent", None),
    ("SMS Sent", None),
    ("Email Sent", None),
    ("Number Collected", None),
    ("Decision Pending", None),
    ("Will Visit Later", None),
]

CRM_MASTERS = [
    ("lead_categories", CrmLeadCategory, ["Hot", "Warm", "Cold"]),
    (
        "professions",
        CrmProfession,
        ["Service", "Business", "Doctor", "Engineer", "Teacher", "Housewife", "Student", "Other"],
    ),
    (
        "lead_sources",
        CrmLeadSource,
        ["Facebook", "Lead Fair", "Personal", "Walk-in", "Phone Call", "Website", "Referral"],
    ),
    (
        "areas",
        CrmArea,
        [
            "Dhanmondi",
            "Gulshan",
            "Banani",
            "Uttara",
            "Mirpur",
            "Mohammadpur",
            "Bashundhara",
            "Savar",
            "Purbachal",
            "Chattogram",
        ],
    ),
    ("visit_places", CrmVisitPlace, ["Office", "Project Site", "Client Home", "Client Office"]),
    (
        "task_types",
        CrmTaskType,
        ["Follow-up Call", "Site Visit", "Document Collection", "Payment Follow-up", "Meeting"],
    ),
    ("requirement_types", CrmRequirementType, ["Flat", "Land", "Plot", "Commercial Space"]),
    ("visit_statuses", CrmVisitStatus, ["Scheduled", "Visited", "Cancelled", "Missed"]),
    (
        "offers",
        CrmOffer,
        ["5% Discount", "10% Discount", "Free Parking", "Booking Waiver", "Custom Offer"],
    ),
]

# Projects are the company's real projects: they are added in CRM Settings, never seeded.
CRM_PROJECTS: list[str] = []
CRM_CAMPAIGNS = ["Fair campaign name"]
# Earlier seeds named the default campaign "Facebook Lead Form"; keep the row
# (and any leads that use it) and rename it in place. Names are matched
# ignoring case and surrounding spaces; duplicates are merged into one row.
RENAMED_CAMPAIGNS = {
    "Facebook Lead Form": "Fair campaign name",
    "Fair Campaign": "Fair campaign name",
    "Shimanto": "Fair campaign name",
}
# Sample rows that earlier seeds created. They are removed when nothing uses them.
OLD_SAMPLE_PROJECTS = ["Sunset Project One", "Sunset Green Valley", "Sunset Lake View"]
OLD_SAMPLE_CAMPAIGNS = ["Eid Campaign", "Winter Campaign"]
CRM_PRICE_RANGES = [
    ("Below 50 Lakh", 0, 5_000_000),
    ("50-80 Lakh", 5_000_000, 8_000_000),
    ("80 Lakh-1 Crore", 8_000_000, 10_000_000),
    ("1-2 Crore", 10_000_000, 20_000_000),
    ("Above 2 Crore", 20_000_000, 0),
]

CRM_SETTINGS = [
    ("facebook_auto_assign_enabled", False, "Auto-assign new Facebook leads using performance scores"),
    ("facebook_auto_assign_weights", {"conversion": 0.5, "follow_up": 0.3, "load": 0.2}, "Weights for Facebook performance auto-assignment"),
    # An empty list means nobody is eligible (opt-in).
    ("facebook_eligible_user_ids", [], "Sales users eligible for Facebook auto-assignment"),
    ("workload_thresholds", {"amber": 15, "red": 25}, "Amber and red workload limits (upcoming follow-ups plus overdue)"),
    ("workload_upcoming_days", 7, "Days counted as upcoming workload"),
    ("workload_rebalance_rules", {"upcoming_guard_hours": 48, "min_age_days": 7, "recent_move_days": 14}, "Guardrails for workload rebalancing"),
    ("workload_auto_assign_enabled", False, "Assign new Facebook leads to the person with the fewest upcoming follow-ups"),
]


def _get_or_create(db: Session, model, defaults: dict, **filters):
    row = db.scalar(select(model).filter_by(**filters))
    if row is None:
        row = model(**filters, **defaults)
        db.add(row)
        db.flush()
    return row


def _merge_campaign(session: Session, old: CrmCampaign, target: CrmCampaign) -> None:
    for field in ("source_id", "facebook_form_id", "description"):
        if getattr(target, field) is None and getattr(old, field) is not None:
            setattr(target, field, getattr(old, field))
    if old.sort_order < target.sort_order:
        target.sort_order = old.sort_order
    session.execute(update(CrmLead).where(CrmLead.campaign_id == old.id).values(campaign_id=target.id))
    session.execute(update(CrmFbLead).where(CrmFbLead.campaign_id == old.id).values(campaign_id=target.id))
    session.delete(old)


def _rename_campaigns(session: Session) -> None:
    for old_name, new_name in RENAMED_CAMPAIGNS.items():
        old_rows = session.scalars(
            select(CrmCampaign).where(func.lower(func.trim(CrmCampaign.name)) == old_name.strip().lower())
        ).all()
        if not old_rows:
            continue
        target = session.scalar(
            select(CrmCampaign).where(func.lower(func.trim(CrmCampaign.name)) == new_name.strip().lower())
        )
        # Keep the existing old-name row (its links, source and order) and fold
        # any duplicate campaign row into it.
        keep = old_rows[0]
        extras = list(old_rows[1:])
        if target is not None and target.id != keep.id:
            extras.append(target)
        for other in extras:
            _merge_campaign(session, other, keep)
        if keep.name != new_name:
            keep.name = new_name
        print(f"Campaign {old_name!r} -> {new_name!r}")
        session.flush()


def _remove_unused_samples(session: Session) -> None:
    """Delete the sample projects/campaigns from earlier seeds if no record refers to them."""
    project_refs = [
        (CrmLead, "project_id"),
        (CrmLeadRequirement, "project_id"),
        (CrmDealNegotiation, "project_id"),
        (CrmFbLead, "project_id"),
        (CrmLeadActivity, "property_project_id"),
    ]
    campaign_refs = [(CrmLead, "campaign_id"), (CrmFbLead, "campaign_id")]
    for model, names, refs in (
        (CrmProjectLookup, OLD_SAMPLE_PROJECTS, project_refs),
        (CrmCampaign, OLD_SAMPLE_CAMPAIGNS, campaign_refs),
    ):
        for row in session.scalars(select(model).where(model.name.in_(names))).all():
            used = any(
                session.scalar(select(ref_model.id).where(getattr(ref_model, column) == row.id).limit(1))
                for ref_model, column in refs
            )
            if not used:
                session.delete(row)
    session.flush()


REMOVED_ROLES = ["accounts", "hrm", "inventory", "project", "viewer"]
REMOVED_GROUPS = ["project", "inventory", "requisition", "billing", "reports"]
REMOVED_MODULES = ["project", "inventory", "requisition", "accounts", "billing", "hrm", "reports"]
REMOVED_SEQUENCES = ["requisition", "purchase", "voucher", "invoice", "receipt", "work_order", "booking", "salary"]
REMOVED_PRINT_TEMPLATES = ["receipt", "invoice", "purchase_order", "voucher", "salary_slip"]
REMOVED_WORKFLOWS = ["requisition", "purchase", "voucher"]


def _remove_non_crm_setup(session: Session) -> None:
    """Remove non-CRM setup rows that earlier seeds created. Anything in use is kept."""
    for row in session.scalars(select(Role).where(Role.slug.in_(REMOVED_ROLES))).all():
        if session.scalar(select(User.id).where(User.role_id == row.id).limit(1)) is None:
            session.delete(row)
    for row in session.scalars(select(PermissionGroup).where(PermissionGroup.code.in_(REMOVED_GROUPS))).all():
        for permission in session.scalars(select(RolePermission).where(RolePermission.permission_group_id == row.id)).all():
            session.delete(permission)
        session.delete(row)
    for code, name, module in (("accounts", "Financial Years", "settings"), ("hrm", "Employees", "settings")):
        group = session.scalar(select(PermissionGroup).where(PermissionGroup.code == code))
        if group is not None:
            group.name, group.module = name, module
    for row in session.scalars(select(Module).where(Module.code.in_(REMOVED_MODULES))).all():
        session.delete(row)
    for row in session.scalars(select(DocumentSequence).where(DocumentSequence.key.in_(REMOVED_SEQUENCES))).all():
        if row.next_number <= 1:
            session.delete(row)
    for row in session.scalars(select(PrintTemplate).where(PrintTemplate.document_type.in_(REMOVED_PRINT_TEMPLATES))).all():
        session.delete(row)
    for row in session.scalars(select(ApprovalWorkflow).where(ApprovalWorkflow.document_type.in_(REMOVED_WORKFLOWS))).all():
        if session.scalar(select(ApprovalRequest.id).where(ApprovalRequest.workflow_id == row.id).limit(1)) is None:
            session.delete(row)
    session.flush()


def _give_every_user_a_job_id(session: Session, admin: User | None) -> int:
    """Users sign in with their employee's Job ID, so every user needs a linked employee.

    The admin gets ADMIN_JOB_ID (default ADMIN); everyone else gets the next YYYYNNNN code.
    Existing links are never changed.
    """
    from app.services.employees import create_employee_for_user, find_employee_by_code

    added = 0
    for user in session.scalars(select(User).where(User.employee_id.is_(None)).order_by(User.created_at)).all():
        code = None
        if admin is not None and user.id == admin.id:
            wanted = (settings.admin_job_id or "ADMIN").strip()
            existing = find_employee_by_code(session, wanted)
            linked = existing and session.scalar(select(User.id).where(User.employee_id == existing.id))
            if existing is not None and not linked:
                user.employee_id = existing.id
                added += 1
                continue
            if existing is None:
                code = wanted
        create_employee_for_user(session, user, code=code)
        added += 1
    if added:
        session.flush()
    return added


def _move_admin_job_id(session: Session, admin: User | None) -> bool:
    """Give the admin ADMIN_JOB_ID when it still has the default Job ID ADMIN.

    With Supabase sign-in the admin must have the Job ID of their Supabase login.
    Only the default code is replaced, and never onto a Job ID another employee has.
    """
    from app.services.employees import find_employee_by_code

    wanted = (settings.admin_job_id or "ADMIN").strip()
    if admin is None or admin.employee is None or wanted.upper() == "ADMIN":
        return False
    if admin.employee.employee_code.upper() != "ADMIN" or find_employee_by_code(session, wanted) is not None:
        return False
    admin.employee.employee_code = wanted
    session.flush()
    return True


def seed(db: Session | None = None) -> dict:
    owns_session = db is None
    session = db or SessionLocal()
    summary: dict[str, int] = {}
    try:
        groups_by_code: dict[str, PermissionGroup] = {}
        for code, name, module, sort_order in PERMISSION_GROUPS:
            group = _get_or_create(
                session,
                PermissionGroup,
                {"name": name, "module": module, "sort_order": sort_order},
                code=code,
            )
            groups_by_code[code] = group

        roles_by_slug: dict[str, Role] = {}
        for name, slug, description in ROLES:
            role = _get_or_create(
                session,
                Role,
                {"name": name, "description": description, "is_system": True},
                slug=slug,
            )
            roles_by_slug[slug] = role

        for slug, matrix in MATRIX.items():
            role = roles_by_slug[slug]
            # Add only the missing (role, group) rows so permissions edited in the
            # Roles screen are never overwritten, but new groups reach old roles.
            have = set(
                session.scalars(
                    select(RolePermission.permission_group_id).where(RolePermission.role_id == role.id)
                ).all()
            )
            for code, (view_all, view, edit, delete) in matrix.items():
                if groups_by_code[code].id in have:
                    continue
                session.add(
                    RolePermission(
                        role_id=role.id,
                        permission_group_id=groups_by_code[code].id,
                        view_all=view_all,
                        view=view,
                        edit=edit,
                        delete=delete,
                    )
                )

        for code, name, description, enabled, sort_order in MODULES:
            _get_or_create(
                session,
                Module,
                {"name": name, "description": description, "is_enabled": enabled, "sort_order": sort_order},
                code=code,
            )

        for key, value, group_name, description in SETTINGS:
            _get_or_create(
                session,
                Setting,
                {"value": value, "group_name": group_name, "description": description},
                key=key,
            )
        # Replace the old placeholder address left by earlier seeds; real values are never touched.
        old_address = session.scalar(select(Setting).where(Setting.key == "company_address"))
        if old_address is not None and old_address.value == "Demo address, Dhaka, Bangladesh":
            old_address.value = "Dhaka, Bangladesh"
        old_name = session.scalar(select(Setting).where(Setting.key == "company_name"))
        if old_name is not None and old_name.value == "Sunset ERP":
            old_name.value = "Sunset CRM"

        for key, prefix, padding, reset_period, description in SEQUENCES:
            _get_or_create(
                session,
                DocumentSequence,
                {"prefix": prefix, "padding": padding, "next_number": 1, "reset_period": reset_period, "description": description},
                key=key,
            )

        # Older databases were seeded with the prefix "LEAD-". Fix it only while
        # no lead code has been issued yet.
        lead_sequence = session.scalar(select(DocumentSequence).where(DocumentSequence.key == "lead"))
        if lead_sequence and lead_sequence.prefix == "LEAD-" and lead_sequence.next_number == 1:
            lead_sequence.prefix = "L"

        crm_module = session.scalar(select(Module).where(Module.code == "crm"))
        if (
            crm_module is not None
            and not crm_module.is_enabled
            and lead_sequence is not None
            and lead_sequence.next_number == 1
        ):
            # Fresh CRM (no lead code issued): turn the module on.
            crm_module.is_enabled = True

        for name, trigger_key, body in SMS_TEMPLATES:
            _get_or_create(
                session,
                SmsTemplate,
                {"trigger_key": trigger_key, "body": body, "is_active": True},
                name=name,
            )

        for name, document_type, description in PRINT_TEMPLATES:
            _get_or_create(
                session,
                PrintTemplate,
                {
                    "document_type": document_type,
                    "header": "{company_name}",
                    "footer": "Generated by Sunset CRM",
                    "terms": "This is a system-generated document.",
                    "signature": "Authorised Signature",
                    "is_default": True,
                },
                name=name,
            )

        for name, document_type, description in WORKFLOWS:
            _get_or_create(
                session,
                ApprovalWorkflow,
                {"name": name, "description": description, "is_active": True},
                document_type=document_type,
            )

        # ------------------------------------------------------------------ #
        # CRM masters
        # ------------------------------------------------------------------ #
        stages_by_name: dict[str, CrmLeadStage] = {}
        for index, (name, probability) in enumerate(CRM_LEAD_STAGES, start=1):
            stage = _get_or_create(
                session,
                CrmLeadStage,
                {
                    "probability": probability,
                    "sort_order": index * 10,
                    "funnel_order": CRM_FUNNEL_ORDER.get(name),
                    "is_active": True,
                },
                name=name,
            )
            stages_by_name[name] = stage

        for index, (name, stage_name) in enumerate(CRM_COMMUNICATION_STATUSES, start=1):
            _get_or_create(
                session,
                CrmCommunicationStatus,
                {
                    "mapped_stage_id": stages_by_name[stage_name].id if stage_name else None,
                    "sort_order": index * 10,
                    "is_active": True,
                },
                name=name,
            )

        for _key, model, names in CRM_MASTERS:
            for index, name in enumerate(names, start=1):
                _get_or_create(
                    session,
                    model,
                    {"sort_order": index * 10, "is_active": True},
                    name=name,
                )

        for index, name in enumerate(CRM_PROJECTS, start=1):
            _get_or_create(session, CrmProjectLookup, {"sort_order": index * 10, "is_active": True}, name=name)

        _rename_campaigns(session)
        for index, name in enumerate(CRM_CAMPAIGNS, start=1):
            _get_or_create(session, CrmCampaign, {"sort_order": index * 10, "is_active": True}, name=name)

        _remove_unused_samples(session)
        _remove_non_crm_setup(session)

        for index, (name, minimum, maximum) in enumerate(CRM_PRICE_RANGES, start=1):
            _get_or_create(
                session,
                CrmPriceRange,
                {"min_amount": minimum, "max_amount": maximum, "sort_order": index * 10, "is_active": True},
                name=name,
            )

        for key, value, description in CRM_SETTINGS:
            _get_or_create(
                session,
                CrmSetting,
                {"value": value, "description": description},
                key=key,
            )

        _get_or_create(
            session,
            FinancialYear,
            {"start_date": date(2026, 7, 1), "end_date": date(2027, 6, 30), "is_current": True, "is_closed": False},
            name="FY 2026-2027",
        )

        admin_created = False
        admin = None
        if settings.admin_email and settings.admin_password:
            email = settings.admin_email.strip().lower()
            admin = session.scalar(select(User).where(User.email == email))
            if admin is None:
                admin = User(
                    name=settings.admin_name,
                    email=email,
                    password_hash=hash_password(settings.admin_password),
                    role_id=roles_by_slug["super_admin"].id,
                    status="active",
                )
                session.add(admin)
                session.flush()
                admin_created = True
                session.add(
                    Notification(
                        user_id=admin.id,
                        title="Welcome to Sunset CRM",
                        message="Your foundation is ready. Start with Settings to add branches, employees and users.",
                        notification_type="info",
                    )
                )
        else:
            print("ADMIN_EMAIL / ADMIN_PASSWORD not set - no admin account was created.")

        job_ids_added = _give_every_user_a_job_id(session, admin)
        _move_admin_job_id(session, admin)

        session.commit()
        summary = {
            "permission_groups": len(PERMISSION_GROUPS),
            "roles": len(ROLES),
            "modules": len(MODULES),
            "settings": len(SETTINGS),
            "document_sequences": len(SEQUENCES),
            "sms_templates": len(SMS_TEMPLATES),
            "print_templates": len(PRINT_TEMPLATES),
            "approval_workflows": len(WORKFLOWS),
            "crm_lead_stages": len(CRM_LEAD_STAGES),
            "crm_communication_statuses": len(CRM_COMMUNICATION_STATUSES),
            "crm_masters": sum(len(names) for _key, _model, names in CRM_MASTERS) + len(CRM_PROJECTS) + len(CRM_CAMPAIGNS) + len(CRM_PRICE_RANGES),
            "admin_created": int(admin_created),
        }
        return summary
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


if __name__ == "__main__":  # pragma: no cover
    result = seed()
    print("Seed complete:")
    for key, value in result.items():
        print(f"  {key}: {value}")
