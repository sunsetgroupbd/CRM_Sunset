"""Changes the assistant can propose. Nothing here writes to the database.

Each proposal is a request to an ordinary CRM endpoint. The chat shows it with Confirm and
Cancel; only Confirm sends it, as the signed-in person, so the endpoint's own permission and
lead-scope checks decide. The wording on the card is built here, never by the model.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.crm.common import (
    can_reassign_leads,
    duplicate_mobile_info,
    lead_scope,
    try_clean_mobile,
)
from app.core.clock import local_now
from app.core.permissions import get_permissions
from app.models import (
    CrmCommunicationStatus,
    CrmLead,
    CrmLeadCategory,
    CrmLeadSource,
    CrmLeadStage,
    User,
)
from app.schemas.crm import (
    AssignPayload,
    ConvertPayload,
    FollowUpPayload,
    JunkPayload,
    LeadPayload,
    NotePayload,
    SoldPayload,
    StagePayload,
)

MAX_ACTIONS = 5


class Refused(Exception):
    """Why a change cannot be proposed; the model reads it and tells the person."""


def _string(**extra: Any) -> dict:
    return {"type": "string", **extra}


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "name": name,
        "description": description + " Shows the person a Confirm button; nothing changes until they press it.",
        "input_schema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
    }


_CODE = _string(description="Lead code such as L000123.")

TOOLS = [
    _tool("add_note", "Add a note to a lead.", {"lead_code": _CODE, "note": _string()}, ["lead_code", "note"]),
    _tool(
        "add_follow_up",
        "Record a follow-up or call and schedule the next one. A next_type of visit also books a visit.",
        {
            "lead_code": _CODE,
            "communication_status": _string(description="Exact status name, e.g. Call Received."),
            "comment": _string(description="What happened, in the person's words."),
            "next_type": _string(enum=["follow_up", "call", "task", "visit", "stop"]),
            "next_at": _string(description="Dhaka date and time, YYYY-MM-DDTHH:MM. Omit only for stop."),
        },
        ["lead_code", "communication_status", "comment", "next_type"],
    ),
    _tool("change_stage", "Move a lead to another stage.", {"lead_code": _CODE, "stage": _string()}, ["lead_code", "stage"]),
    _tool(
        "create_lead",
        "Create a new lead.",
        {"name": _string(), "mobile": _string(), "source": _string(), "address": _string(), "note": _string()},
        ["name", "mobile"],
    ),
    _tool(
        "edit_lead",
        "Change a lead's details. Send only what changes.",
        {
            "lead_code": _CODE, "name": _string(), "mobile": _string(), "address": _string(),
            "source": _string(), "category": _string(),
        },
        ["lead_code"],
    ),
    _tool(
        "assign_lead",
        "Assign or transfer a lead to a person (name or Job ID).",
        {"lead_code": _CODE, "person": _string(), "role": _string(enum=["sr", "cr"])},
        ["lead_code", "person"],
    ),
    _tool(
        "junk_restore_delete",
        "Move a lead to junk, restore it from junk, or delete it. Junk needs a reason.",
        {"lead_code": _CODE, "action": _string(enum=["junk", "restore", "delete"]), "reason": _string()},
        ["lead_code", "action"],
    ),
    _tool(
        "mark_sold",
        "Mark a lead as sold.",
        {"lead_code": _CODE, "amount": {"type": "number"}, "sold_date": _string(description="YYYY-MM-DD")},
        ["lead_code", "amount"],
    ),
    _tool("convert_to_customer", "Convert a lead to a customer.", {"lead_code": _CODE}, ["lead_code"]),
]


def _need(db: Session, user: User, group: str, flag: str) -> None:
    if not (get_permissions(db, user.role_id).get(group) or {}).get(flag):
        raise Refused("This person's role does not allow that.")


def _lead(db: Session, user: User, code: Any) -> CrmLead:
    lead = db.scalar(
        lead_scope(
            select(CrmLead).where(func.upper(CrmLead.lead_code) == str(code or "").strip().upper(),
                                  CrmLead.is_deleted.is_(False)),
            db, user,
        )
    )
    if lead is None:
        raise Refused("No lead with that code is visible to this person.")
    return lead


def _by_name(db: Session, model: Any, name: str, label: str) -> Any:
    found = db.scalar(
        select(model).where(func.lower(func.trim(model.name)) == str(name).strip().lower(), model.is_active.is_(True))
    )
    if found is None:
        names = ", ".join(db.scalars(select(model.name).where(model.is_active.is_(True)).order_by(model.sort_order)).all())
        raise Refused(f"No {label} called {name!r}. Choose one of: {names}")
    return found


def _person(db: Session, term: str) -> User:
    wanted = str(term).strip().lower()
    people = db.scalars(select(User).where(User.status == "active")).all()
    exact = [p for p in people if wanted in {p.name.lower(), (p.job_id or "").lower()}]
    found = exact or [p for p in people if wanted and wanted in p.name.lower()]
    if len(found) != 1:
        names = ", ".join(f"{p.name} ({p.job_id})" for p in found[:8])
        raise Refused(f"Which person? Matches: {names}" if found else f"No active person matches {term!r}.")
    return found[0]


def _checked(schema: type[BaseModel], body: dict) -> dict:
    """``body`` as the endpoint will accept it, keeping only the fields that were given."""
    try:
        return schema.model_validate(body).model_dump(mode="json", include=set(body))
    except ValidationError as exc:
        raise Refused("; ".join(str(item.get("msg")) for item in exc.errors()[:3])) from None


def _action(title: str, details: list[str], path: str, body: dict | None = None, method: str = "post") -> dict:
    return {
        "id": uuid.uuid4().hex,
        "title": title,
        "details": [line for line in details if line],
        "method": method,
        "path": path,
        "body": body,
    }


def _label(lead: CrmLead) -> str:
    return f"{lead.lead_code} {lead.name}"


def _add_note(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    lead = _lead(db, user, args.get("lead_code"))
    body = _checked(NotePayload, {"note": args.get("note")})
    return _action(f"Add a note to {_label(lead)}", [body["note"]], f"/crm/leads/{lead.id}/notes", body)


def _add_follow_up(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    lead = _lead(db, user, args.get("lead_code"))
    if lead.status != "active":
        raise Refused("Follow-ups are only for active leads.")
    status = _by_name(db, CrmCommunicationStatus, args.get("communication_status", ""), "communication status")
    next_type = args.get("next_type")
    raw = {"communication_status_id": status.id, "comment": args.get("comment"), "next_activity_type": next_type}
    when = None
    if next_type != "stop":
        try:
            when = datetime.fromisoformat(str(args.get("next_at"))).replace(tzinfo=None)
        except ValueError:
            raise Refused("Ask for the next date and time.") from None
        if when < local_now(db):
            raise Refused("The next date and time cannot be in the past.")
        raw["next_activity_at"] = when
    body = _checked(FollowUpPayload, raw)
    upcoming = f"Next: {next_type.replace('_', ' ')} on {when:%d %b %Y, %I:%M %p}" if when else "Nothing more planned"
    return _action(
        f"Add a follow-up to {_label(lead)}",
        [f"Status: {status.name}", body["comment"], upcoming],
        f"/crm/leads/{lead.id}/follow-ups",
        body,
    )


def _change_stage(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    lead = _lead(db, user, args.get("lead_code"))
    stage = _by_name(db, CrmLeadStage, args.get("stage", ""), "stage")
    current = db.get(CrmLeadStage, lead.stage_id) if lead.stage_id else None
    return _action(
        f"Change stage of {_label(lead)}",
        [f"{current.name if current else 'No stage'} to {stage.name}"],
        f"/crm/leads/{lead.id}/stage",
        _checked(StagePayload, {"stage_id": stage.id}),
    )


def _create_lead(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    raw = {key: args[key] for key in ("name", "mobile", "address", "note") if args.get(key)}
    source = _by_name(db, CrmLeadSource, args["source"], "source") if args.get("source") else None
    if source:
        raw["lead_source_id"] = source.id
    body = _checked(LeadPayload, raw)
    duplicates = duplicate_mobile_info(db, user, body["mobile"])
    return _action(
        f"Create lead {body['name']}",
        [
            f"Mobile: {body['mobile']}",
            f"Source: {source.name}" if source else "",
            f"Address: {body['address']}" if body.get("address") else "",
            f"Note: {body['note']}" if body.get("note") else "",
            "No one is assigned.",
            f"Warning: {duplicates['count']} lead(s) already use this mobile." if duplicates["duplicate"] else "",
        ],
        "/crm/leads",
        body,
    )


def _edit_lead(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    lead = _lead(db, user, args.get("lead_code"))
    changes: dict[str, Any] = {}
    lines: list[str] = []
    for key, label in (("name", "Name"), ("mobile", "Mobile"), ("address", "Address")):
        if args.get(key):
            value = try_clean_mobile(args[key]) or args[key] if key == "mobile" else args[key]
            changes[key] = value
            lines.append(f"{label}: {getattr(lead, key) or 'empty'} to {value}")
    for key, model, field in (("source", CrmLeadSource, "lead_source_id"), ("category", CrmLeadCategory, "lead_category_id")):
        if args.get(key):
            row = _by_name(db, model, args[key], key)
            changes[field] = row.id
            lines.append(f"{key.title()}: {row.name}")
    if not changes:
        raise Refused("Nothing to change.")
    body = _checked(LeadPayload, {"name": lead.name, "mobile": lead.mobile, **changes})
    return _action(f"Edit {_label(lead)}", lines, f"/crm/leads/{lead.id}", body, method="put")


def _assign_lead(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    if not can_reassign_leads(db, user):
        raise Refused("Only a G.L, C.O, T.L or an admin can assign or transfer leads.")
    lead = _lead(db, user, args.get("lead_code"))
    target = _person(db, args.get("person", ""))
    role = args.get("role") or "sr"
    previous_id = lead.assigned_sr_id if role == "sr" else lead.assigned_cr_id
    previous = db.get(User, previous_id) if previous_id else None
    return _action(
        f"Assign {_label(lead)}",
        [f"{role.upper().replace('SR', 'SE')}: {previous.name if previous else 'no one'} to {target.name} ({target.job_id})"],
        "/crm/leads/bulk/assign",
        _checked(AssignPayload, {"lead_ids": [lead.id], "user_id": target.id, "role": role}),
    )


def _junk_restore_delete(db: Session, user: User, args: dict) -> dict:
    action = args.get("action")
    if action not in {"junk", "restore", "delete"}:
        raise Refused("action must be junk, restore or delete.")
    _need(db, user, "crm", "delete" if action == "delete" else "edit")
    lead = _lead(db, user, args.get("lead_code"))
    path = f"/crm/leads/{lead.id}"
    if action == "delete":
        return _action(f"Delete {_label(lead)}", ["It moves to the deleted list."], path, method="delete")
    if action == "restore":
        return _action(f"Restore {_label(lead)} from junk", [], f"{path}/restore", {})
    body = _checked(JunkPayload, {"reason": args.get("reason")})
    return _action(f"Move {_label(lead)} to junk", [f"Reason: {body['reason']}"], f"{path}/junk", body)


def _mark_sold(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm_sold", "edit")
    lead = _lead(db, user, args.get("lead_code"))
    raw = {"sold_amount": args.get("amount")}
    if args.get("sold_date"):
        raw["sold_date"] = args["sold_date"]
    body = _checked(SoldPayload, raw)
    return _action(
        f"Mark {_label(lead)} as sold",
        [f"Amount: {body['sold_amount']:,.2f}", f"Date: {body.get('sold_date') or 'today'}"],
        f"/crm/leads/{lead.id}/sold",
        body,
    )


def _convert(db: Session, user: User, args: dict) -> dict:
    _need(db, user, "crm", "edit")
    lead = _lead(db, user, args.get("lead_code"))
    return _action(
        f"Convert {_label(lead)} to a customer", [], f"/crm/leads/{lead.id}/convert",
        _checked(ConvertPayload, {}),
    )


HANDLERS = {
    "add_note": _add_note,
    "add_follow_up": _add_follow_up,
    "change_stage": _change_stage,
    "create_lead": _create_lead,
    "edit_lead": _edit_lead,
    "assign_lead": _assign_lead,
    "junk_restore_delete": _junk_restore_delete,
    "mark_sold": _mark_sold,
    "convert_to_customer": _convert,
}
