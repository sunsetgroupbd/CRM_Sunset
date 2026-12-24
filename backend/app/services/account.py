"""Signed-in user's own account: read-only details and optional profile picture."""

import uuid
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.models import Attachment

AVATAR_ENTITY = "user_avatar"
MAX_AVATAR_BYTES = 5 * 1024 * 1024
AVATAR_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})


def get_avatar_attachment(db: Session, user_id: str) -> Attachment | None:
    return db.scalar(
        select(Attachment)
        .where(Attachment.entity_type == AVATAR_ENTITY, Attachment.entity_id == user_id)
        .order_by(Attachment.created_at.desc(), Attachment.id.desc())
        .limit(1)
    )


def has_avatar(db: Session, user_id: str) -> bool:
    return get_avatar_attachment(db, user_id) is not None


def avatar_file_path(stored_name: str) -> Path:
    base = Path(settings.upload_dir).resolve()
    path = (base / stored_name).resolve()
    if base not in path.parents:
        raise AppError(400, "That file path is not allowed.", "invalid_path")
    return path


def sniff_image(data: bytes) -> tuple[str, str] | None:
    """Identify a safe raster image by its bytes; returns (extension, mime type)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data[:6] in {b"GIF87a", b"GIF89a"}:
        return "gif", "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


async def read_avatar_upload(file: UploadFile) -> bytes:
    chunks = bytearray()
    while chunk := await file.read(1024 * 1024):
        chunks.extend(chunk)
        if len(chunks) > MAX_AVATAR_BYTES:
            raise AppError(
                413,
                f"Picture is too large. The maximum size is {MAX_AVATAR_BYTES // (1024 * 1024)} MB.",
                "file_too_large",
            )
    if not chunks:
        raise AppError(422, "Please choose a picture to upload.", "empty_file")
    return bytes(chunks)


def _remove_old_avatars(db: Session, user_id: str) -> list[str]:
    """Delete old avatar rows and return their stored file names."""
    rows = db.scalars(
        select(Attachment).where(
            Attachment.entity_type == AVATAR_ENTITY, Attachment.entity_id == user_id
        )
    ).all()
    names: list[str] = []
    for row in rows:
        names.append(row.stored_name)
        db.delete(row)
    return names


def unlink_avatar_files(stored_names: list[str]) -> None:
    for stored_name in stored_names:
        try:
            avatar_file_path(stored_name).unlink(missing_ok=True)
        except AppError:
            pass


def save_avatar(
    db: Session, user_id: str, file: UploadFile, data: bytes
) -> tuple[Attachment, list[str]]:
    detected = sniff_image(data)
    if detected is None:
        raise AppError(
            422,
            "Please upload a JPG, PNG, WebP or GIF image.",
            "invalid_file_type",
        )
    extension, mime = detected
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.{extension}"
    path = upload_dir / stored_name
    path.write_bytes(data)
    try:
        old_names = _remove_old_avatars(db, user_id)
        attachment = Attachment(
            entity_type=AVATAR_ENTITY,
            entity_id=user_id,
            filename=(file.filename or f"profile-picture.{extension}")[:255],
            stored_name=stored_name,
            mime_type=mime,
            size_bytes=len(data),
            uploaded_by=user_id,
        )
        db.add(attachment)
        db.flush()
        return attachment, old_names
    except Exception:
        path.unlink(missing_ok=True)
        raise


def delete_avatar(db: Session, user_id: str) -> list[str]:
    return _remove_old_avatars(db, user_id)
