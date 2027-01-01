from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, now_utc
from app.models.core import TimestampMixin, new_id


class CrmLookupMixin(TimestampMixin):
    """Shared shape for the simple CRM master tables."""

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class CrmLeadStage(Base):
    __tablename__ = "crm_lead_stages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    probability: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Position in the sales funnel report. NULL means the stage is not part of the funnel.
    funnel_order: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmCommunicationStatus(Base):
    __tablename__ = "crm_communication_statuses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    mapped_stage_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_lead_stages.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmLeadCategory(Base, CrmLookupMixin):
    __tablename__ = "crm_lead_categories"


class CrmProfession(Base, CrmLookupMixin):
    __tablename__ = "crm_professions"


class CrmLeadSource(Base, CrmLookupMixin):
    __tablename__ = "crm_lead_sources"


class CrmArea(Base, CrmLookupMixin):
    __tablename__ = "crm_areas"


class CrmVisitPlace(Base, CrmLookupMixin):
    __tablename__ = "crm_visit_places"


class CrmTaskType(Base, CrmLookupMixin):
    __tablename__ = "crm_task_types"


class CrmPriceRange(Base, CrmLookupMixin):
    __tablename__ = "crm_price_ranges"

    min_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    max_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)


class CrmRequirementType(Base, CrmLookupMixin):
    __tablename__ = "crm_requirement_types"


class CrmVisitStatus(Base, CrmLookupMixin):
    __tablename__ = "crm_visit_statuses"


class CrmOffer(Base, CrmLookupMixin):
    __tablename__ = "crm_offers"


class CrmProjectLookup(Base, CrmLookupMixin):
    __tablename__ = "crm_projects_lookup"


class CrmCampaign(Base):
    __tablename__ = "crm_campaigns"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_lead_sources.id", ondelete="SET NULL")
    )
    facebook_form_id: Mapped[str | None] = mapped_column(String(120))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmTeam(Base):
    __tablename__ = "crm_teams"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    leader_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmTeamMember(Base):
    __tablename__ = "crm_team_members"
    __table_args__ = (UniqueConstraint("team_id", "user_id", name="uq_crm_team_member"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    team_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_teams.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmLead(Base):
    __tablename__ = "crm_leads"
    __table_args__ = (
        Index("ix_crm_leads_mobile", "mobile"),
        Index("ix_crm_leads_assigned_sr", "assigned_sr_id"),
        Index("ix_crm_leads_next_activity", "next_activity_at"),
        Index("ix_crm_leads_status", "status"),
        Index("ix_crm_leads_stage_id", "stage_id"),
        Index("ix_crm_leads_team_id", "team_id"),
        Index("ix_crm_leads_lead_date", "lead_date"),
        Index("ix_crm_leads_assigned_cr", "assigned_cr_id"),
        Index("ix_crm_leads_created_by", "created_by"),
        Index("ix_crm_leads_last_activity", "last_activity_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    lead_date: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    mobile: Mapped[str] = mapped_column(String(20), nullable=False)
    secondary_phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(150))
    address: Mapped[str | None] = mapped_column(Text)
    organization: Mapped[str | None] = mapped_column(String(150))
    designation: Mapped[str | None] = mapped_column(String(120))
    profession_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_professions.id", ondelete="SET NULL")
    )
    birth_date: Mapped[date | None] = mapped_column(Date)
    anniversary_date: Mapped[date | None] = mapped_column(Date)
    lead_source_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_lead_sources.id", ondelete="SET NULL")
    )
    campaign_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_campaigns.id", ondelete="SET NULL")
    )
    lead_category_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_lead_categories.id", ondelete="SET NULL")
    )
    area_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_areas.id", ondelete="SET NULL")
    )
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_projects_lookup.id", ondelete="SET NULL")
    )
    assigned_sr_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    assigned_cr_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    team_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_teams.id", ondelete="SET NULL")
    )
    stage_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_lead_stages.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    junk_reason: Mapped[str | None] = mapped_column(String(255))
    junked_at: Mapped[datetime | None] = mapped_column(DateTime)
    junked_by: Mapped[str | None] = mapped_column(String(36))
    converted_at: Mapped[datetime | None] = mapped_column(DateTime)
    sold_at: Mapped[datetime | None] = mapped_column(DateTime)
    sold_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    sold_by: Mapped[str | None] = mapped_column(String(36))
    sold_date: Mapped[date | None] = mapped_column(Date)
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_activity_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_activity_type: Mapped[str | None] = mapped_column(String(30))
    next_assignee_id: Mapped[str | None] = mapped_column(String(36))
    next_activity_note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(36))
    updated_by: Mapped[str | None] = mapped_column(String(36))


class CrmLeadStageHistory(Base):
    __tablename__ = "crm_lead_stage_history"
    __table_args__ = (
        Index("ix_crm_lead_stage_history_lead_id", "lead_id"),
        Index("ix_crm_lead_stage_history_to_stage_id", "to_stage_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    from_stage_id: Mapped[str | None] = mapped_column(String(36))
    to_stage_id: Mapped[str | None] = mapped_column(String(36))
    changed_by: Mapped[str | None] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(String(30), default="manual", nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmLeadActivity(Base):
    __tablename__ = "crm_lead_activities"
    __table_args__ = (
        Index("ix_crm_lead_activities_lead_created", "lead_id", "created_at"),
        Index("ix_crm_lead_activities_user_created", "created_by", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    communication_status_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_communication_statuses.id", ondelete="SET NULL")
    )
    activity_type: Mapped[str] = mapped_column(String(30), default="follow_up", nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    sales_possibility: Mapped[int | None] = mapped_column(Integer)
    property_project_id: Mapped[str | None] = mapped_column(String(36))
    property_type: Mapped[str | None] = mapped_column(String(40))
    property_description: Mapped[str | None] = mapped_column(String(255))
    listed_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    offered_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    pricing_notes: Mapped[str | None] = mapped_column(String(500))
    next_activity_type: Mapped[str | None] = mapped_column(String(30))
    next_activity_at: Mapped[datetime | None] = mapped_column(DateTime)
    next_assignee_id: Mapped[str | None] = mapped_column(String(36))
    next_note: Mapped[str | None] = mapped_column(String(500))
    # The lead's previous scheduled next-activity time that this activity completed.
    fulfilled_due_at: Mapped[datetime | None] = mapped_column(DateTime)
    visit_id: Mapped[str | None] = mapped_column(String(36))
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmLeadRequirement(Base):
    __tablename__ = "crm_lead_requirements"
    __table_args__ = (Index("ix_crm_lead_requirements_lead_id", "lead_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    price_range_id: Mapped[str | None] = mapped_column(String(36))
    requirement_type_id: Mapped[str | None] = mapped_column(String(36))
    size: Mapped[str | None] = mapped_column(String(80))
    area_id: Mapped[str | None] = mapped_column(String(36))
    property_type: Mapped[str | None] = mapped_column(String(40))
    project_id: Mapped[str | None] = mapped_column(String(36))
    pricing_notes: Mapped[str | None] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmLeadNote(Base):
    __tablename__ = "crm_lead_notes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    note: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmVisit(Base):
    __tablename__ = "crm_visits"
    __table_args__ = (
        Index("ix_crm_visits_visit_date", "visit_date"),
        Index("ix_crm_visits_assigned_user", "assigned_user_id"),
        Index("ix_crm_visits_lead_id", "lead_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    visit_place_id: Mapped[str | None] = mapped_column(String(36))
    visit_date: Mapped[date] = mapped_column(Date, nullable=False)
    visit_time: Mapped[str | None] = mapped_column(String(10))
    assigned_user_id: Mapped[str | None] = mapped_column(String(36))
    visit_status_id: Mapped[str | None] = mapped_column(String(36))
    note: Mapped[str | None] = mapped_column(String(500))
    outcome: Mapped[str | None] = mapped_column(Text)
    visit_type: Mapped[str] = mapped_column(String(20), default="visit", nullable=False)
    task_type_id: Mapped[str | None] = mapped_column(String(36))
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class LegacyCrmDealNegotiation(Base):
    """Legacy table kept so existing negotiation rows stay untouched.

    The Deal Negotiation feature was removed from the app and API. The table
    stays in the schema so no migration drops or rewrites existing data.
    """

    __tablename__ = "crm_deal_negotiations"
    __table_args__ = (Index("ix_crm_deal_negotiations_lead_id", "lead_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[str | None] = mapped_column(String(36))
    property_description: Mapped[str | None] = mapped_column(String(255))
    client_offer: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    counter_offer: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    listed_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    final_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    round_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    approval_request_id: Mapped[str | None] = mapped_column(String(36))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmLeadAssignment(Base):
    __tablename__ = "crm_lead_assignments"
    __table_args__ = (
        Index("ix_crm_lead_assignments_lead_id", "lead_id"),
        Index("ix_crm_lead_assignments_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="CASCADE"), nullable=False
    )
    from_user_id: Mapped[str | None] = mapped_column(String(36))
    to_user_id: Mapped[str | None] = mapped_column(String(36))
    assignment_type: Mapped[str] = mapped_column(String(30), default="assign", nullable=False)
    assignment_role: Mapped[str] = mapped_column(String(5), default="sr", nullable=False)
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmFbLead(Base):
    __tablename__ = "crm_fb_leads"
    __table_args__ = (Index("ix_crm_fb_leads_mobile", "mobile"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    mobile: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(150))
    project_id: Mapped[str | None] = mapped_column(String(36))
    project_name: Mapped[str | None] = mapped_column(String(150))
    campaign_id: Mapped[str | None] = mapped_column(String(36))
    form_id: Mapped[str | None] = mapped_column(String(120))
    # Facebook leadgen id; unique so the same lead is never stored twice.
    external_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    raw_payload: Mapped[object | None] = mapped_column(JSON)
    remarks: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    duplicate_flag: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    assigned_user_id: Mapped[str | None] = mapped_column(String(36))
    converted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    converted_lead_id: Mapped[str | None] = mapped_column(String(36))
    assignment_note: Mapped[str | None] = mapped_column(String(500))
    reviewed_by: Mapped[str | None] = mapped_column(String(36))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmCustomer(Base):
    __tablename__ = "crm_customers"
    __table_args__ = (Index("ix_crm_customers_mobile", "mobile"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    customer_code: Mapped[str | None] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    mobile: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str | None] = mapped_column(String(150))
    address: Mapped[str | None] = mapped_column(Text)
    profession_id: Mapped[str | None] = mapped_column(String(36))
    source_lead_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="SET NULL")
    )
    converted_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    converted_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmCallLog(Base):
    """Manual call records now; mobile call-log sync can fill the same table later."""

    __tablename__ = "crm_call_logs"
    __table_args__ = (
        Index("ix_crm_call_logs_user_call_time", "user_id", "call_time"),
        Index("ix_crm_call_logs_lead_id", "lead_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    lead_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_leads.id", ondelete="SET NULL")
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    phone: Mapped[str | None] = mapped_column(String(20))
    call_type: Mapped[str] = mapped_column(String(20), default="outgoing", nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    call_time: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    notes: Mapped[str | None] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    # Fields reserved for the later mobile call-log sync.
    device_call_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    communication_status_id: Mapped[str | None] = mapped_column(String(36))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)


class CrmMeeting(Base):
    """Meetings sent by the Sunset Call Dashboard (indoor, outdoor, team, MG, fair).

    One row per Dashboard meeting, upserted by ``external_id``. Business dates and
    times are naive Asia/Dhaka; ``source_updated_at`` and ``created_at`` are UTC.
    """

    __tablename__ = "crm_meetings"
    __table_args__ = (
        Index("ix_crm_meetings_meeting_date", "meeting_date"),
        Index("ix_crm_meetings_user_date", "user_id", "meeting_date"),
        Index("ix_crm_meetings_lead_id", "lead_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    external_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    job_id: Mapped[str] = mapped_column(String(30), nullable=False)
    employee_name: Mapped[str | None] = mapped_column(String(150))
    meeting_date: Mapped[date] = mapped_column(Date, nullable=False)
    meeting_type: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str | None] = mapped_column(String(200))
    start_time: Mapped[str | None] = mapped_column(String(5))
    end_time: Mapped[str | None] = mapped_column(String(5))
    duration_min: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    purpose: Mapped[str | None] = mapped_column(String(30))
    lead_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("crm_leads.id", ondelete="SET NULL"))
    customer_name: Mapped[str | None] = mapped_column(String(150))
    customer_mobile: Mapped[str | None] = mapped_column(String(20))
    customer_lead_code: Mapped[str | None] = mapped_column(String(30))
    customer_stage: Mapped[str | None] = mapped_column(String(10))
    clients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    guests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    extra_clients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    extra_guests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("crm_campaigns.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    # The "meeting" activity this meeting wrote on its lead (updated, not repeated, on later syncs).
    lead_activity_id: Mapped[str | None] = mapped_column(String(36))
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Deleted in the CRM by a Super Admin: later syncs must not bring it back.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime)
    source_updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    synced_by: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmSalesActivity(Base):
    """Sales activity pulled from the Sunset Call Dashboard.

    ``kind`` is ``exchange`` (a lead moved from one employee to another), ``dial`` (a dial on a
    lead from the CRM, also after it left New Assignment) or ``junk`` (a junk lead, waiting or given out). One row per Dashboard row, upserted by (kind, external_id). The
    Dashboard's own row is kept in ``raw`` so the fields can be re-read without fetching again.
    ``happened_at`` and ``source_updated_at`` are UTC.
    """

    __tablename__ = "crm_sales_activities"
    __table_args__ = (
        UniqueConstraint("kind", "external_id", name="uq_crm_sales_activities_kind_external"),
        Index("ix_crm_sales_activities_kind_time", "kind", "happened_at"),
        Index("ix_crm_sales_activities_user_id", "user_id"),
        Index("ix_crm_sales_activities_from_user_id", "from_user_id"),
        Index("ix_crm_sales_activities_lead_id", "lead_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    lead_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("crm_leads.id", ondelete="SET NULL"))
    lead_code: Mapped[str | None] = mapped_column(String(40))
    customer_name: Mapped[str | None] = mapped_column(String(150))
    customer_mobile: Mapped[str | None] = mapped_column(String(20))
    # The caller (dial), the employee who received the lead (exchange) or its current holder (junk).
    user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    job_id: Mapped[str | None] = mapped_column(String(30))
    employee_name: Mapped[str | None] = mapped_column(String(150))
    # The employee the lead moved away from (exchange) or who marked it junk (junk).
    from_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    from_job_id: Mapped[str | None] = mapped_column(String(30))
    from_name: Mapped[str | None] = mapped_column(String(150))
    # The admin who made the move (exchange) or gave the junk lead out.
    by_user_id: Mapped[str | None] = mapped_column(String(36))
    by_job_id: Mapped[str | None] = mapped_column(String(30))
    by_name: Mapped[str | None] = mapped_column(String(150))
    happened_at: Mapped[datetime | None] = mapped_column(DateTime)
    duration_sec: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[str | None] = mapped_column(String(60))
    connected: Mapped[bool | None] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict | None] = mapped_column(JSON)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Deleted by a CRM user. The row is kept, emptied, so a later fetch does not bring it back.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)


class CrmSetting(Base):
    __tablename__ = "crm_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    value: Mapped[object | None] = mapped_column(JSON)
    description: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(36))
