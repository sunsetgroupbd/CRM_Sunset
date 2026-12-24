import os
import re
import uuid
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user, require_permission
from app.api.utils import count_query, page_dict, search_clause, sort_statement
from app.core.audit import record_audit
from app.core.config import settings
from app.core.database import get_db, now_utc
from app.core.errors import AppError
from app.core.permissions import can_view_all, ensure_permission
from app.models import Attachment, AuditLog, ImportJob, Notification, User
from app.schemas.auth import AuditLogOut
from app.schemas.common import Page
from app.schemas.core import AttachmentOut, ImportJobOut, MessageResponse, NotificationOut
from app.services.crm_reminders import generate_crm_notifications

router = APIRouter(tags=["Notifications, audit, files and imports"])

ENTITY_GROUP = {
    "employee": "hrm",
    "user": "user_management",
    "branch": "settings",
    "department": "settings",
    "designation": "settings",
    "role": "roles_permissions",
    "approval_request": "approvals",
    "integration_credential": "integrations",
    "crm_lead": "crm",
}


def entity_permission_group(entity_type: str) -> str:
    return ENTITY_GROUP.get(entity_type, "settings")


# Profile pictures are managed only through /auth/me/avatar.
RESERVED_ENTITY_TYPES = frozenset({"user_avatar"})

# Allowed upload extensions and the type they are always served with.
ALLOWED_UPLOADS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
    ".txt": "text/plain",
}

_MAGIC = {
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".pdf": (b"%PDF-",),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".docx": (b"PK\x03\x04",),
    ".xlsx": (b"PK\x03\x04",),
}


def _content_matches(suffix: str, head: bytes) -> bool:
    """Check the first bytes so an HTML page cannot be uploaded as a 'picture'."""
    if suffix == ".webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if suffix in (".csv", ".txt"):
        sample = head[:4096]
        lowered = sample.lower().lstrip()
        return b"\x00" not in sample and not lowered.startswith((b"<!doctype", b"<html", b"<svg", b"<script"))
    return any(head.startswith(magic) for magic in _MAGIC.get(suffix, ()))


def _clean_filename(raw: str | None) -> str:
    """Display name only: no folders, no control characters, at most 200 characters."""
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = "".join(char for char in name if char.isprintable() and char not in '"<>|\u202e\u202d')
    name = name.strip(" .") or "file"
    if len(name) > 200:
        stem, dot, ext = name.rpartition(".")
        ext = ext[:10] if dot else ""
        name = (stem if dot else name)[: 200 - len(ext) - 1] + (f".{ext}" if ext else "")
    return name


# --------------------------------------------------------------------------- #
# Notifications (always current user's own)
# --------------------------------------------------------------------------- #
@router.get("/notifications", response_model=Page[NotificationOut])
def list_notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    unread_only: bool = False,
    notification_type: str | None = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    generate_crm_notifications(db, user)
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    if notification_type:
        stmt = stmt.where(Notification.notification_type == notification_type)
    total = count_query(db, stmt)
    items = db.scalars(
        stmt.order_by(Notification.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return page_dict(items, total, page, page_size)


@router.get("/notifications/unread-count")
def unread_count(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    generate_crm_notifications(db, user)
    count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == user.id, Notification.is_read.is_(False)
        )
    )
    return {"unread": int(count or 0)}


@router.post("/notifications/read-all", response_model=MessageResponse)
def mark_all_read(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(
        select(Notification).where(Notification.user_id == user.id, Notification.is_read.is_(False))
    ).all()
    for row in rows:
        row.is_read = True
    db.commit()
    return MessageResponse(message="All notifications marked as read.")


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_read(
    notification_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.get(Notification, notification_id)
    if row is None or row.user_id != user.id:
        raise AppError(404, "That notification was not found.", "not_found")
    row.is_read = True
    db.commit()
    db.refresh(row)
    return row


# --------------------------------------------------------------------------- #
# Audit log (read-only)
# --------------------------------------------------------------------------- #
@router.get("/audit-logs", response_model=Page[AuditLogOut])
def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    search: str | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("audit_logs", "view")),
):
    base = select(AuditLog)
    if search:
        term = f"%{search.strip()}%"
        base = base.where(
            AuditLog.entity_type.ilike(term)
            | AuditLog.action.ilike(term)
            | AuditLog.entity_id.ilike(term)
        )
    if action:
        base = base.where(AuditLog.action == action)
    if entity_type:
        base = base.where(AuditLog.entity_type == entity_type)
    if date_from:
        base = base.where(AuditLog.created_at >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        base = base.where(AuditLog.created_at <= datetime.combine(date_to, datetime.max.time()))
    total = count_query(db, base)
    stmt = sort_statement(base, AuditLog, "created_at", "desc", {"created_at", "action", "entity_type"})
    rows = db.execute(
        stmt.add_columns(User.name)
        .outerjoin(User, AuditLog.user_id == User.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        AuditLogOut(
            id=log.id,
            user_id=log.user_id,
            user_name=user_name,
            action=log.action,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            old_values=log.old_values,
            new_values=log.new_values,
            ip_address=log.ip_address,
            created_at=log.created_at,
        )
        for log, user_name in rows
    ]
    return page_dict(items, total, page, page_size)


# --------------------------------------------------------------------------- #
# Attachments
# --------------------------------------------------------------------------- #
def _attachment_path(stored_name: str) -> Path:
    base = Path(settings.upload_dir).resolve()
    path = (base / stored_name).resolve()
    if base not in path.parents:
        raise AppError(400, "That file path is not allowed.", "invalid_path")
    return path


def _ensure_lead_in_scope(db: Session, user: User, lead_id: str) -> None:
    """Lead files follow lead visibility: a lead outside the user's scope is a 404."""
    from app.api.v1.crm.common import get_lead

    get_lead(db, user, lead_id, include_deleted=True)


def _check_attachment_access(db: Session, user: User, attachment: Attachment, action: str) -> None:
    group = entity_permission_group(attachment.entity_type)
    ensure_permission(db, user, group, action)
    if attachment.entity_type == "crm_lead":
        _ensure_lead_in_scope(db, user, attachment.entity_id)
        return
    if not can_view_all(db, user, group) and attachment.uploaded_by != user.id:
        raise AppError(403, "You can only open files that you uploaded.", "permission_denied")


@router.get("/attachments", response_model=Page[AttachmentOut])
def list_attachments(
    entity_type: str,
    entity_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    group = entity_permission_group(entity_type)
    ensure_permission(db, user, group, "view")
    if entity_type == "crm_lead":
        _ensure_lead_in_scope(db, user, entity_id)
    stmt = select(Attachment).where(
        Attachment.entity_type == entity_type, Attachment.entity_id == entity_id
    )
    if entity_type != "crm_lead" and not can_view_all(db, user, group):
        stmt = stmt.where(Attachment.uploaded_by == user.id)
    total = count_query(db, stmt)
    items = db.scalars(
        stmt.order_by(Attachment.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return page_dict(items, total, page, page_size)


@router.post("/attachments", response_model=AttachmentOut, status_code=201)
async def upload_attachment(
    request: Request,
    entity_type: str = Form(...),
    entity_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not re.match(r"^[a-z0-9_]{2,50}$", entity_type):
        raise AppError(422, "Invalid record type for the file.", "invalid_entity_type")
    if not entity_id or len(entity_id) > 36:
        raise AppError(422, "Invalid record for the file.", "invalid_entity_id")
    group = entity_permission_group(entity_type)
    ensure_permission(db, user, group, "edit")
    if entity_type == "crm_lead":
        _ensure_lead_in_scope(db, user, entity_id)

    if entity_type in RESERVED_ENTITY_TYPES:
        raise AppError(422, "Invalid record type for the file.", "invalid_entity_type")

    filename = _clean_filename(file.filename)
    suffix = Path(filename).suffix.lower()
    mime = ALLOWED_UPLOADS.get(suffix)
    if mime is None:
        raise AppError(422, "This file type is not allowed. Please upload an image, PDF, Word, Excel, CSV or text file.", "invalid_file_type")

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    path = upload_dir / stored_name
    size = 0
    max_bytes = settings.max_upload_mb * 1024 * 1024
    first_chunk = True
    try:
        with path.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                if first_chunk:
                    first_chunk = False
                    if not _content_matches(suffix, chunk):
                        handle.close()
                        path.unlink(missing_ok=True)
                        raise AppError(422, "The file content does not match its type.", "invalid_file_type")
                size += len(chunk)
                if size > max_bytes:
                    handle.close()
                    path.unlink(missing_ok=True)
                    raise AppError(
                        413,
                        f"File is too large. The maximum size is {settings.max_upload_mb} MB.",
                        "file_too_large",
                    )
                handle.write(chunk)
    finally:
        await file.close()
    if size == 0:
        path.unlink(missing_ok=True)
        raise AppError(422, "Please choose a file to upload.", "empty_file")

    attachment = Attachment(
        entity_type=entity_type,
        entity_id=entity_id,
        filename=filename,
        stored_name=stored_name,
        mime_type=mime,
        size_bytes=size,
        uploaded_by=user.id,
    )
    db.add(attachment)
    db.flush()
    record_audit(
        db, user.id, "create", "attachment", attachment.id,
        new_values={"filename": attachment.filename, "entity_type": entity_type, "entity_id": entity_id},
        request=request,
    )
    db.commit()
    db.refresh(attachment)
    return attachment


@router.get("/attachments/{attachment_id}/download")
def download_attachment(
    attachment_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    attachment = db.get(Attachment, attachment_id)
    if attachment is None:
        raise AppError(404, "That file was not found.", "not_found")
    _check_attachment_access(db, user, attachment, "view")
    path = _attachment_path(attachment.stored_name)
    if not path.exists():
        raise AppError(404, "The stored file is missing. Please upload it again.", "file_missing")
    # Always a download with the type from our own allowlist, never rendered inline.
    suffix = Path(attachment.stored_name).suffix.lower()
    media_type = ALLOWED_UPLOADS.get(suffix, "application/octet-stream")
    return FileResponse(
        path,
        media_type=media_type,
        filename=attachment.filename,
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


# --------------------------------------------------------------------------- #
# Import jobs (list only in Phase 0; Excel processing arrives with CRM)
# --------------------------------------------------------------------------- #
@router.get("/import-jobs", response_model=Page[ImportJobOut])
def list_import_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    search: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings", "view")),
):
    stmt = select(ImportJob).options(selectinload(ImportJob.errors))
    group = "settings"
    if not can_view_all(db, user, group):
        stmt = stmt.where(ImportJob.created_by == user.id)
    clause = search_clause([ImportJob.filename, ImportJob.import_type], search)
    if clause is not None:
        stmt = stmt.where(clause)
    if status:
        stmt = stmt.where(ImportJob.status == status)
    total = count_query(db, stmt)
    items = db.scalars(
        stmt.order_by(ImportJob.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return page_dict(items, total, page, page_size)
