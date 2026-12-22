from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.schemas.common import ORMModel
from app.schemas.core import clean_bd_mobile


class LookupPayload(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=255)
    is_active: bool = True
    sort_order: int = 0
    probability: int | None = Field(default=None, ge=0, le=100)
    funnel_order: int | None = Field(default=None, ge=1, le=1000)
    mapped_stage_id: str | None = None
    source_id: str | None = None
    facebook_form_id: str | None = Field(default=None, max_length=120)
    start_date: date | None = None
    end_date: date | None = None
    leader_user_id: str | None = None
    member_ids: list[str] | None = None
    min_amount: float | None = Field(default=None, ge=0)
    max_amount: float | None = Field(default=None, ge=0)
    form_id: str | None = None


class LookupOut(ORMModel):
    id: str
    name: str
    description: str | None = None
    is_active: bool = True
    sort_order: int = 0
    probability: int | None = None
    funnel_order: int | None = None
    mapped_stage_id: str | None = None
    mapped_stage_name: str | None = None
    source_id: str | None = None
    source_name: str | None = None
    facebook_form_id: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    leader_user_id: str | None = None
    leader_name: str | None = None
    member_ids: list[str] = []
    member_names: list[str] = []
    min_amount: float | None = None
    max_amount: float | None = None
    warnings: list[str] = []
    created_at: datetime | None = None


class TeamPayload(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=255)
    leader_user_id: str | None = None
    member_ids: list[str] = []
    is_active: bool = True
    sort_order: int = 0


PROPERTY_TYPES = ("Used", "Ready", "Ongoing", "Land Share", "Land")
PropertyType = Literal["Used", "Ready", "Ongoing", "Land Share", "Land"]


class LeadFilters(BaseModel):
    """Every lead-list filter. Shared by list, export, bulk-by-filter, SMS and the dashboard."""

    search: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    category_id: str | None = None
    team_id: str | None = None
    project_id: str | None = None
    area_id: str | None = None
    area_ids: str | None = None  # comma separated ids
    source_id: str | None = None
    campaign_id: str | None = None
    sr_id: str | None = None
    cr_id: str | None = None
    profession_id: str | None = None
    creator_id: str | None = None
    stage_id: str | None = None  # a stage id, or "none" for leads without a stage
    status: Literal["active", "junk", "converted", "deleted"] | None = None
    lead_type: Literal["converted", "non_converted", "new", "sold", "without_stage"] | None = None
    occasion: Literal["birthday", "anniversary"] | None = None
    include_junk: bool = False


class LeadPayload(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    mobile: str
    lead_date: date | None = None
    secondary_phone: str | None = None
    email: EmailStr | None = None
    address: str | None = None
    organization: str | None = Field(default=None, max_length=150)
    designation: str | None = Field(default=None, max_length=120)
    profession_id: str | None = None
    birth_date: date | None = None
    anniversary_date: date | None = None
    lead_source_id: str | None = None
    campaign_id: str | None = None
    lead_category_id: str | None = None
    area_id: str | None = None
    project_id: str | None = None
    assigned_sr_id: str | None = None
    assigned_cr_id: str | None = None
    stage_id: str | None = None
    note: str | None = None

    @field_validator("mobile")
    @classmethod
    def validate_mobile(cls, value: str) -> str:
        result = clean_bd_mobile(value)
        if result is None:
            raise ValueError("Mobile number must be 11 digits and start with 01.")
        return result

    @field_validator("secondary_phone")
    @classmethod
    def validate_secondary(cls, value: str | None) -> str | None:
        return clean_bd_mobile(value)


class FollowUpPayload(BaseModel):
    communication_status_id: str
    comment: str = Field(min_length=2, max_length=4000)
    sales_possibility: int | None = Field(default=None, ge=0, le=100)
    activity_type: Literal["follow_up", "call", "task", "visit"] = "follow_up"
    property_project_id: str | None = None
    property_type: PropertyType | None = None
    property_description: str | None = Field(default=None, max_length=255)
    listed_price: float | None = Field(default=None, ge=0)
    offered_price: float | None = Field(default=None, ge=0)
    pricing_notes: str | None = Field(default=None, max_length=500)
    next_activity_type: Literal["follow_up", "call", "task", "visit", "stop"] = "follow_up"
    next_activity_at: datetime | None = None
    next_assignee_id: str | None = None
    next_note: str | None = Field(default=None, max_length=500)
    visit_place_id: str | None = None
    call_type: Literal["outgoing", "incoming", "missed"] | None = None
    duration_seconds: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def next_date_required(self):
        if self.next_activity_type != "stop" and self.next_activity_at is None:
            raise ValueError(
                "Please choose the next date and time, or choose Stop if nothing more is planned."
            )
        return self


class RequirementPayload(BaseModel):
    price_range_id: str | None = None
    requirement_type_id: str | None = None
    size: str | None = Field(default=None, max_length=80)
    area_id: str | None = None
    property_type: PropertyType | None = None
    project_id: str | None = None
    pricing_notes: str | None = Field(default=None, max_length=500)
    description: str | None = None


class NotePayload(BaseModel):
    note: str = Field(min_length=1, max_length=4000)


def _check_hhmm(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    try:
        parsed = time.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError("Please enter the visit time as HH:MM, for example 14:30.") from exc
    if len(value.strip()) != 5 or parsed.second or parsed.microsecond:
        raise ValueError("Please enter the visit time as HH:MM, for example 14:30.")
    return parsed.strftime("%H:%M")


class VisitPayload(BaseModel):
    lead_id: str
    visit_place_id: str | None = None
    visit_date: date
    visit_time: str | None = Field(default=None, max_length=10)
    assigned_user_id: str | None = None
    note: str | None = Field(default=None, max_length=500)
    visit_type: Literal["visit", "task"] = "visit"
    task_type_id: str | None = None

    @field_validator("visit_time")
    @classmethod
    def _time(cls, value):
        return _check_hhmm(value)


class VisitUpdatePayload(BaseModel):
    visit_place_id: str | None = None
    visit_date: date | None = None
    visit_time: str | None = Field(default=None, max_length=10)
    assigned_user_id: str | None = None
    note: str | None = Field(default=None, max_length=500)
    task_type_id: str | None = None

    @field_validator("visit_time")
    @classmethod
    def _time(cls, value):
        return _check_hhmm(value)


class VisitCompletePayload(BaseModel):
    outcome: str = Field(min_length=2, max_length=4000)
    communication_status_id: str | None = None
    next_activity_type: Literal["follow_up", "call", "task", "visit", "stop"] = "stop"
    next_activity_at: datetime | None = None
    next_assignee_id: str | None = None
    next_note: str | None = Field(default=None, max_length=500)
    visit_place_id: str | None = None

    @model_validator(mode="after")
    def next_date_required(self):
        if self.next_activity_type != "stop" and self.next_activity_at is None:
            raise ValueError("Please choose the next date and time, or choose Stop if nothing more is planned.")
        return self


class VisitCancelPayload(BaseModel):
    reason: str = Field(min_length=2, max_length=255)


class NegotiationPayload(BaseModel):
    project_id: str | None = None
    property_description: str | None = Field(default=None, max_length=255)
    client_offer: float | None = Field(default=None, ge=0)
    counter_offer: float | None = Field(default=None, ge=0)
    listed_price: float | None = Field(default=None, ge=0)
    final_price: float | None = Field(default=None, ge=0)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _needs_something(self):
        if not any(
            value is not None
            for value in (self.client_offer, self.counter_offer, self.listed_price, self.final_price)
        ) and not (self.property_description or "").strip():
            raise ValueError("Enter at least one price or a property description for this negotiation round.")
        return self


class JunkPayload(BaseModel):
    reason: str = Field(min_length=2, max_length=255)


class ConvertPayload(BaseModel):
    allow_duplicate: bool = False
    name: str | None = None
    email: EmailStr | None = None
    address: str | None = None


class SoldPayload(BaseModel):
    sold_date: date | None = None
    sold_amount: float = Field(gt=0)
    note: str | None = Field(default=None, max_length=500)


class StagePayload(BaseModel):
    stage_id: str
    reason: str = Field(default="manual", max_length=30)
    note: str | None = Field(default=None, max_length=500)


class _BulkTarget(BaseModel):
    """Either explicit lead ids, or the current filters ("apply to all filtered")."""

    lead_ids: list[str] = []
    filters: LeadFilters | None = None

    @model_validator(mode="after")
    def need_target(self):
        if not self.lead_ids and self.filters is None:
            raise ValueError("Please select at least one lead.")
        return self


class AssignPayload(_BulkTarget):
    user_id: str
    role: Literal["sr", "cr"] = "sr"
    note: str | None = Field(default=None, max_length=500)


class TransferPayload(_BulkTarget):
    to_user_id: str
    role: Literal["sr", "cr"] = "sr"
    note: str | None = Field(default=None, max_length=500)


class ShufflePayload(_BulkTarget):
    user_ids: list[str] = Field(min_length=1)
    role: Literal["sr", "cr"] = "sr"
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    dry_run: bool = False
    note: str | None = Field(default=None, max_length=500)


class RebalancePayload(BaseModel):
    """Who to relieve and how far the plan may go. No seed: the plan is deterministic."""

    user_ids: list[str] = []
    role: Literal["sr", "cr"] = "sr"
    team_id: str | None = None
    include_upcoming: bool = False
    max_per_user: int | None = Field(default=None, ge=1, le=500)


class BulkStatusPayload(_BulkTarget):
    reason: str | None = Field(default=None, max_length=255)


class BulkConvertPayload(_BulkTarget):
    allow_duplicate: bool = False


class SmsPayload(BaseModel):
    """Recipients come from ``lead_ids`` (selected rows) or ``filters`` (the whole filtered list)."""

    lead_ids: list[str] = []
    filters: LeadFilters | None = None
    template_id: str | None = None
    body: str = Field(min_length=1, max_length=2000)
    wish_type: Literal["none", "birthday", "anniversary"] = "none"
    wish_date_from: date | None = None
    wish_date_to: date | None = None


class CrmSettingUpdate(BaseModel):
    value: object


class FbConvertPayload(BaseModel):
    mode: Literal["user", "auto", "unassigned"] | None = None
    assigned_user_id: str | None = None
    allow_duplicate: bool = False
    # Used when the inbox row has no valid mobile number yet.
    mobile: str | None = None


class FbTransferPayload(BaseModel):
    assigned_user_id: str


class FbUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    mobile: str | None = None
    email: str | None = Field(default=None, max_length=150)
    remarks: str | None = None
    project_name: str | None = Field(default=None, max_length=150)


class FbTestPayload(BaseModel):
    """A clearly labelled TEST lead for the inbox. Never used by the live webhook."""

    name: str = Field(min_length=2, max_length=150)
    mobile: str | None = None
    email: str | None = None
    form_id: str | None = None
    project: str | None = None
    remarks: str | None = None
