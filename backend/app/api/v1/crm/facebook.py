"""Facebook lead intake (disabled until credentials exist) and the staging inbox.

Rules that never change:

* The webhook creates nothing unless Facebook credentials exist **and** the request carries a valid
  ``X-Hub-Signature-256`` for the raw body (HMAC-SHA256 with the app secret).
* Native Meta ``leadgen`` notifications only carry a lead id. Reading the lead needs the Graph API,
  which is not connected, so they are logged and create no inbox rows.
* Inbox rows never get a made-up mobile number. Converting a row needs a valid one.
"""

import hashlib
import hmac
import json
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import record_assignment, require_assignable_user, team_for_user, try_clean_mobile, user_names
from app.core import rate_limit
from app.core.audit import record_audit
from app.core.clock import local_today, utc_bounds_for_local_dates
from app.core.config import settings
from app.core.database import get_db, now_utc
from app.core.errors import AppError, not_found
from app.core.numbering import next_document_number
from app.core.security import decrypt_secret
from app.models import (
    CrmCampaign,
    CrmFbLead,
    CrmLead,
    CrmLeadNote,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmProjectLookup,
    IntegrationCredential,
    Notification,
    User,
)
from app.schemas.crm import FbConvertPayload, FbTestPayload, FbTransferPayload, FbUpdatePayload
from app.services.crm_assignment import (
    eligible_users,
    notify_crm_admins,
    performance_config,
    performance_scores,
    pick_performance_user,
    workload_auto_assign,
)
from app.services.crm_workload import pick_least_loaded_user

router = APIRouter()
GROUP = "crm_facebook"
WEBHOOK_PATH = "/api/v1/crm/facebook/webhook"
NOT_CONNECTED = "Facebook is not connected yet. Add the verify token and app secret in Settings > Integrations first."


# --------------------------------------------------------------------------- #
# Credentials
# --------------------------------------------------------------------------- #
def _credential(db: Session, key_name: str) -> str | None:
    row = db.scalar(
        select(IntegrationCredential).where(
            IntegrationCredential.provider == "facebook",
            IntegrationCredential.key_name == key_name,
            IntegrationCredential.is_active.is_(True),
        )
    )
    if row is None:
        return None
    try:
        return decrypt_secret(row.encrypted_value) or None
    except Exception:
        return None


def _facebook_credentials(db: Session) -> dict[str, str | None]:
    return {"verify_token": _credential(db, "verify_token"), "app_secret": _credential(db, "app_secret")}


def _audit_attempt(db: Session, request: Request, result: str, **extra) -> None:
    # The webhook is public; cap how many audit rows one IP can create.
    if not rate_limit.allow_event(request, "fb_webhook_audit", 30, 60):
        return
    record_audit(
        db, None, "webhook_attempt", "facebook", None, new_values={"result": result, **extra}, request=request
    )
    db.commit()


def _not_configured_response(db: Session, request: Request, what: str) -> JSONResponse:
    _audit_attempt(db, request, "not_configured", method=what)
    return JSONResponse(
        status_code=503,
        content={
            "detail": NOT_CONNECTED + " No leads were accepted.",
            "code": "facebook_not_configured",
        },
    )


@router.get("/facebook/webhook")
def verify_webhook(
    request: Request,
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    db: Session = Depends(get_db),
):
    token = _facebook_credentials(db)["verify_token"]
    if not token:
        return _not_configured_response(db, request, "GET")
    if hub_mode == "subscribe" and hub_verify_token and hmac.compare_digest(hub_verify_token, token):
        return PlainTextResponse(content=hub_challenge or "")
    _audit_attempt(db, request, "verify_token_mismatch")
    return JSONResponse(
        status_code=403,
        content={"detail": "The Facebook verify token did not match.", "code": "facebook_verify_failed"},
    )


def _valid_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.strip())


async def _read_capped_body(request: Request) -> bytes | None:
    limit = settings.webhook_max_bytes
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            return None
    return bytes(body)


@router.post("/facebook/webhook")
async def receive_webhook(request: Request, db: Session = Depends(get_db)):
    raw = await _read_capped_body(request)
    if raw is None:
        _audit_attempt(db, request, "too_large")
        return JSONResponse(status_code=413, content={"detail": "The request body is too large.", "code": "payload_too_large"})
    creds = _facebook_credentials(db)
    if not creds["verify_token"] or not creds["app_secret"]:
        return _not_configured_response(db, request, "POST")
    if not _valid_signature(creds["app_secret"], raw, request.headers.get("x-hub-signature-256")):
        _audit_attempt(db, request, "bad_signature", bytes=len(raw))
        return JSONResponse(
            status_code=403,
            content={
                "detail": "The request signature is missing or wrong, so it was ignored.",
                "code": "facebook_bad_signature",
            },
        )
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        _audit_attempt(db, request, "invalid_json")
        return JSONResponse(status_code=400, content={"detail": "The request body is not valid JSON.", "code": "invalid_json"})
    if not isinstance(data, dict):
        _audit_attempt(db, request, "invalid_payload")
        return JSONResponse(status_code=400, content={"detail": "Unexpected payload.", "code": "invalid_payload"})

    if data.get("object") == "page":
        pending = 0
        entries = data.get("entry")
        for entry in entries if isinstance(entries, list) else []:
            changes = entry.get("changes") if isinstance(entry, dict) else None
            for change in changes if isinstance(changes, list) else []:
                if isinstance(change, dict) and change.get("field") == "leadgen":
                    pending += 1
        _audit_attempt(db, request, "graph_api_not_connected", pending_fetch=pending)
        return JSONResponse(
            status_code=202,
            content={
                "accepted": 0,
                "pending_fetch": pending,
                "message": (
                    "Facebook sent a lead notification, but the Graph API is not connected yet, "
                    "so the lead details cannot be read. Nothing was added to the inbox."
                ),
            },
        )

    items = data.get("leads")
    if items is None and data.get("name"):
        items = [data]
    if not isinstance(items, list) or not items:
        _audit_attempt(db, request, "empty_payload")
        return JSONResponse(status_code=422, content={"detail": "No leads were found in the request.", "code": "no_leads"})
    result = ingest_leads(db, [item for item in items if isinstance(item, dict)], test=False)
    record_audit(
        db, None, "facebook_webhook", "crm_fb_lead", (result["ids"] or [None])[0], new_values=result, request=request
    )
    db.commit()
    return {**result, "message": "Facebook leads are in the staging inbox for review."}


# --------------------------------------------------------------------------- #
# Intake
# --------------------------------------------------------------------------- #
def _is_duplicate_mobile(db: Session, mobile: str | None, exclude_id: str | None = None) -> bool:
    if not mobile:
        return False
    if db.scalar(select(CrmLead.id).where(CrmLead.mobile == mobile, CrmLead.is_deleted.is_(False)).limit(1)):
        return True
    stmt = select(CrmFbLead.id).where(
        CrmFbLead.mobile == mobile, CrmFbLead.converted.is_(False), CrmFbLead.is_deleted.is_(False)
    )
    if exclude_id:
        stmt = stmt.where(CrmFbLead.id != exclude_id)
    return db.scalar(stmt.limit(1)) is not None


def _campaign_for_form(db: Session, form_id: str | None) -> str | None:
    if not form_id:
        return None
    return db.scalar(
        select(CrmCampaign.id)
        .where(CrmCampaign.facebook_form_id == form_id, CrmCampaign.is_active.is_(True))
        .order_by(CrmCampaign.created_at)
        .limit(1)
    )


def _project_by_name(db: Session, name: str | None) -> str | None:
    if not name or not name.strip():
        return None
    return db.scalar(
        select(CrmProjectLookup.id).where(func.lower(CrmProjectLookup.name) == name.strip().lower()).limit(1)
    )


def ingest_leads(db: Session, items: list[dict], *, test: bool) -> dict:
    """Create inbox rows from already-verified data (signed webhook or the labelled TEST path)."""
    created = duplicates = skipped = already = 0
    created_ids: list[str] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        if len(name) < 2:
            skipped += 1
            continue
        external_id = str(item.get("external_id") or item.get("leadgen_id") or "").strip() or None
        if external_id and db.scalar(select(CrmFbLead.id).where(CrmFbLead.external_id == external_id)):
            already += 1
            continue
        raw_mobile = str(item.get("mobile") or "").strip()
        mobile = try_clean_mobile(raw_mobile) if raw_mobile else None
        remarks = str(item.get("remarks") or "").strip() or None
        if raw_mobile and not mobile:
            note = f"Mobile number from the form could not be read: {raw_mobile}"
            remarks = f"{remarks}\n{note}" if remarks else note
        form_id = str(item.get("form_id") or "").strip() or None
        project_text = str(item.get("project") or item.get("project_name") or "").strip() or None
        project_id = _project_by_name(db, project_text)
        duplicate = _is_duplicate_mobile(db, mobile)
        row = CrmFbLead(
            name=name,
            mobile=mobile,
            email=(str(item.get("email")).strip() or None) if item.get("email") else None,
            project_id=project_id,
            project_name=project_text,
            campaign_id=_campaign_for_form(db, form_id),
            form_id=form_id,
            external_id=external_id,
            raw_payload={**item, "test": True} if test else item,
            remarks=("[TEST] " + remarks) if test and remarks else ("[TEST]" if test else remarks),
            received_at=now_utc(),
            duplicate_flag=duplicate,
        )
        db.add(row)
        db.flush()
        created_ids.append(row.id)
        created += 1
        duplicates += int(duplicate)
    if created and not test:
        notify_crm_admins(
            db,
            "New Facebook lead",
            f"{created} new Facebook lead(s) are waiting in the inbox for review.",
            "crm_fb_lead",
            None,
        )
    return {
        "accepted": created,
        "duplicates": duplicates,
        "skipped": skipped,
        "already_received": already,
        "ids": created_ids,
    }


@router.post("/facebook/inbox/test")
def add_test_lead(
    payload: FbTestPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    """TEST ONLY. Adds a clearly labelled test row to the inbox so reviewers can practise.

    It does not come from Facebook, never sends notifications and is marked [TEST] everywhere.
    """
    result = ingest_leads(db, [payload.model_dump()], test=True)
    record_audit(
        db, user.id, "facebook_test_lead", "crm_fb_lead", (result["ids"] or [None])[0], new_values=result, request=request
    )
    db.commit()
    return {**result, "message": "A TEST lead was added to the inbox. It did not come from Facebook."}


# --------------------------------------------------------------------------- #
# Inbox
# --------------------------------------------------------------------------- #
def _fb_payload(row: CrmFbLead, names: dict, campaigns: dict, projects: dict) -> dict:
    raw = row.raw_payload if isinstance(row.raw_payload, dict) else {}
    return {
        "id": row.id,
        "name": row.name,
        "mobile": row.mobile,
        "email": row.email,
        "project_id": row.project_id,
        "project_name": projects.get(row.project_id or "") or row.project_name,
        "campaign_id": row.campaign_id,
        "campaign_name": campaigns.get(row.campaign_id or ""),
        "form_id": row.form_id,
        "source_name": "Facebook",
        "remarks": row.remarks,
        "received_at": row.received_at.isoformat(),
        "duplicate_flag": row.duplicate_flag,
        "assigned_user_id": row.assigned_user_id,
        "assigned_user_name": names.get(row.assigned_user_id or ""),
        "converted": row.converted,
        "converted_lead_id": row.converted_lead_id,
        "assignment_note": row.assignment_note,
        "reviewed_by_name": names.get(row.reviewed_by or ""),
        "is_test": bool(raw.get("test")),
        "needs_mobile": row.mobile is None,
    }


def _decorate(db: Session, rows: list[CrmFbLead]) -> list[dict]:
    names = user_names(db, [value for row in rows for value in (row.assigned_user_id, row.reviewed_by)])
    campaign_ids = {row.campaign_id for row in rows if row.campaign_id}
    campaigns = (
        {row.id: row.name for row in db.scalars(select(CrmCampaign).where(CrmCampaign.id.in_(campaign_ids))).all()}
        if campaign_ids
        else {}
    )
    project_ids = {row.project_id for row in rows if row.project_id}
    projects = (
        {row.id: row.name for row in db.scalars(select(CrmProjectLookup).where(CrmProjectLookup.id.in_(project_ids))).all()}
        if project_ids
        else {}
    )
    return [_fb_payload(row, names, campaigns, projects) for row in rows]


@router.get("/facebook/status")
def facebook_status(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "view")),
):
    """Connection state for the inbox banner. Never returns a secret."""
    creds = _facebook_credentials(db)
    connected = bool(creds["verify_token"] and creds["app_secret"])
    return {
        "connected": connected,
        "has_verify_token": bool(creds["verify_token"]),
        "has_app_secret": bool(creds["app_secret"]),
        "graph_api_connected": False,
        "webhook_path": WEBHOOK_PATH,
        "message": (
            "Not connected yet. New Facebook leads will not arrive until the verify token and app secret are added "
            "in Settings > Integrations."
            if not connected
            else "Credentials are saved. Leads from Facebook can only be read once the Graph API connection is added; "
            "until then, notifications are logged and no leads are created."
        ),
    }


@router.get("/facebook/performance")
def facebook_performance(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("crm_config", "view")),
):
    """Configuration plus current scores for the optional Facebook auto-assignment."""
    config = performance_config(db)
    return {
        **config,
        "scores": performance_scores(db),
        "eligible_count": len(eligible_users(db, config)),
        "workload_mode": workload_auto_assign(db),
    }


@router.get("/facebook/inbox")
def facebook_inbox(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    converted: bool | None = None,
    duplicate: bool | None = None,
    campaign_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = select(CrmFbLead).where(CrmFbLead.is_deleted.is_(False))
    if converted is not None:
        stmt = stmt.where(CrmFbLead.converted.is_(converted))
    if duplicate is not None:
        stmt = stmt.where(CrmFbLead.duplicate_flag.is_(duplicate))
    if campaign_id:
        stmt = stmt.where(CrmFbLead.campaign_id == campaign_id)
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    if start:
        stmt = stmt.where(CrmFbLead.received_at >= start)
    if end:
        stmt = stmt.where(CrmFbLead.received_at < end)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                CrmFbLead.name.ilike(term),
                CrmFbLead.mobile.ilike(term),
                CrmFbLead.email.ilike(term),
                CrmFbLead.project_name.ilike(term),
                CrmFbLead.form_id.ilike(term),
            )
        )
    total = count_query(db, stmt)
    rows = db.scalars(stmt.order_by(CrmFbLead.received_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return page_dict(_decorate(db, list(rows)), total, page, page_size)


def _get_row(db: Session, fb_id: str) -> CrmFbLead:
    row = db.get(CrmFbLead, fb_id)
    if row is None or row.is_deleted:
        raise not_found("Facebook lead")
    return row


@router.put("/facebook/inbox/{fb_id}")
def update_fb_lead(
    fb_id: str,
    payload: FbUpdatePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row = _get_row(db, fb_id)
    if row.converted:
        raise AppError(409, "This Facebook lead was already converted, so it cannot be edited.", "already_converted")
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"]:
        row.name = changes["name"].strip()
    if "mobile" in changes:
        raw = (changes["mobile"] or "").strip()
        if raw:
            cleaned = try_clean_mobile(raw)
            if not cleaned:
                raise AppError(422, "Mobile number must be 11 digits and start with 01.", "invalid_mobile")
            row.mobile = cleaned
        else:
            row.mobile = None
    if "email" in changes:
        row.email = (changes["email"] or "").strip() or None
    if "remarks" in changes:
        row.remarks = changes["remarks"]
    if "project_name" in changes:
        text = (changes["project_name"] or "").strip() or None
        row.project_name = text
        row.project_id = _project_by_name(db, text)
    row.duplicate_flag = _is_duplicate_mobile(db, row.mobile, exclude_id=row.id)
    record_audit(db, user.id, "update", "crm_fb_lead", row.id, new_values=changes, request=request)
    db.commit()
    return _decorate(db, [row])[0]


def _choose_assignee(db: Session, row: CrmFbLead, payload: FbConvertPayload) -> tuple[str | None, str]:
    """Return ``(user_id, note)`` for the chosen assignment mode."""
    mode = payload.mode
    config = performance_config(db)
    if mode is None:
        if payload.assigned_user_id:
            mode = "user"
        elif row.assigned_user_id:
            mode = "user"
            payload = payload.model_copy(update={"assigned_user_id": row.assigned_user_id})
        elif config["enabled"]:
            mode = "auto"
        else:
            mode = "unassigned"
    if mode == "user":
        if not payload.assigned_user_id:
            raise AppError(422, "Please choose who should get this lead.", "invalid_user")
        require_assignable_user(db, payload.assigned_user_id)
        return payload.assigned_user_id, "Converted from the Facebook inbox and assigned by a reviewer"
    if mode == "unassigned":
        return None, "Converted from the Facebook inbox and left unassigned"
    if workload_auto_assign(db):
        pick = pick_least_loaded_user(db)
        source = "workload"
    else:
        pick = pick_performance_user(db)
        source = "performance"
    if pick:
        return pick["user_id"], f"Auto-assigned from the Facebook inbox by {source}: {pick['reason']}"
    notify_crm_admins(
        db,
        "Facebook lead needs an owner",
        f"{row.name} could not be auto-assigned because no eligible sales user was found. "
        "Please assign it by hand or update the auto-assign settings.",
        "crm_fb_lead",
        row.id,
    )
    return None, "Left unassigned: no eligible user was available for performance auto-assign"


@router.post("/facebook/inbox/{fb_id}/convert")
def convert_fb_lead(
    fb_id: str,
    payload: FbConvertPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row = _get_row(db, fb_id)
    if row.converted:
        raise AppError(409, "This Facebook lead has already been converted.", "already_converted")
    mobile = row.mobile
    if payload.mobile and payload.mobile.strip():
        mobile = try_clean_mobile(payload.mobile)
        if not mobile:
            raise AppError(422, "Mobile number must be 11 digits and start with 01.", "invalid_mobile")
    if not mobile:
        raise AppError(
            422,
            "Add a valid mobile number first. This Facebook lead has no usable mobile number.",
            "mobile_required",
        )
    existing = db.scalar(select(CrmLead).where(CrmLead.mobile == mobile, CrmLead.is_deleted.is_(False)).limit(1))
    if existing and not payload.allow_duplicate:
        raise AppError(
            409,
            f"A CRM lead with this mobile number already exists ({existing.lead_code}). Choose 'Convert anyway' to continue.",
            "duplicate_mobile",
        )
    assignee_id, assignment_note = _choose_assignee(db, row, payload)
    source = db.scalar(select(CrmLeadSource).where(CrmLeadSource.name == "Facebook"))
    stage = db.scalar(select(CrmLeadStage).where(CrmLeadStage.name == "New Lead"))
    project_id = row.project_id or _project_by_name(db, row.project_name)
    lead = CrmLead(
        lead_code=next_document_number("lead", session=db),
        lead_date=local_today(db),
        name=row.name,
        mobile=mobile,
        email=row.email,
        lead_source_id=source.id if source else None,
        campaign_id=row.campaign_id,
        project_id=project_id,
        assigned_sr_id=assignee_id,
        team_id=team_for_user(db, assignee_id),
        stage_id=stage.id if stage else None,
        status="active",
        created_by=user.id,
        updated_by=user.id,
    )
    db.add(lead)
    db.flush()
    db.add(
        CrmLeadStageHistory(
            lead_id=lead.id,
            to_stage_id=lead.stage_id,
            changed_by=user.id,
            reason="facebook",
            note="Created from the Facebook inbox",
        )
    )
    record_assignment(db, lead, None, assignee_id, "facebook", user.id, assignment_note, "sr")
    note_parts = []
    if row.remarks:
        note_parts.append(f"Facebook form remarks: {row.remarks}")
    if row.project_name and not project_id:
        note_parts.append(f"Project asked for on the form: {row.project_name}")
    if row.form_id:
        note_parts.append(f"Facebook form id: {row.form_id}")
    if note_parts:
        db.add(CrmLeadNote(lead_id=lead.id, note="\n".join(note_parts), created_by=user.id))
    row.mobile = mobile
    row.converted = True
    row.converted_lead_id = lead.id
    row.assigned_user_id = assignee_id
    row.assignment_note = assignment_note
    row.reviewed_by = user.id
    if assignee_id and assignee_id != user.id:
        db.add(
            Notification(
                user_id=assignee_id,
                title="New Facebook lead assigned",
                message=f"{lead.name} ({lead.lead_code}) was assigned to you from the Facebook inbox.",
                notification_type="crm",
                entity_type="crm_lead",
                entity_id=lead.id,
            )
        )
    record_audit(
        db,
        user.id,
        "facebook_convert",
        "crm_fb_lead",
        row.id,
        new_values={"lead_id": lead.id, "assigned_user_id": assignee_id, "note": assignment_note},
        request=request,
    )
    db.commit()
    return {
        "message": "Facebook lead converted to a CRM lead."
        + ("" if assignee_id else " It is not assigned to anyone yet."),
        "lead_id": lead.id,
        "lead_code": lead.lead_code,
        "assigned_user_id": assignee_id,
        "assignment_note": assignment_note,
    }


@router.post("/facebook/inbox/{fb_id}/transfer")
def transfer_fb_lead(
    fb_id: str,
    payload: FbTransferPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row = _get_row(db, fb_id)
    if row.converted:
        raise AppError(409, "This Facebook lead was already converted. Transfer the CRM lead instead.", "already_converted")
    target = require_assignable_user(db, payload.assigned_user_id)
    row.assigned_user_id = target.id
    row.reviewed_by = user.id
    record_audit(db, user.id, "facebook_transfer", "crm_fb_lead", row.id, new_values={"to_user_id": target.id}, request=request)
    db.commit()
    return {"message": f"Facebook lead assigned to {target.name} for review."}


@router.delete("/facebook/inbox/{fb_id}")
def delete_fb_lead(
    fb_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "delete")),
):
    row = _get_row(db, fb_id)
    row.is_deleted = True
    row.reviewed_by = user.id
    record_audit(db, user.id, "delete", "crm_fb_lead", row.id, request=request)
    db.commit()
    return {"message": "Facebook lead removed from the inbox."}
