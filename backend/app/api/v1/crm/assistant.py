"""Staff assistant chat (``app/services/assistant.py``)."""

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.audit import record_audit
from app.core.clock import local_today, utc_bounds_for_local_dates
from app.core.config import settings
from app.core.database import get_db
from app.core.errors import AppError
from app.models import AuditLog, User
from app.services import assistant

router = APIRouter()
GROUP = "crm"
ACTION = "assistant_question"


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)

    @field_validator("messages")
    @classmethod
    def _starts_and_ends_with_user(cls, value: list[ChatMessage]) -> list[ChatMessage]:
        if value[0].role != "user" or value[-1].role != "user" or not value[-1].content.strip():
            raise ValueError("The conversation must start and end with your message.")
        return value


@router.get("/assistant/status")
def assistant_status(_user: User = Depends(require_permission(GROUP, "view"))):
    return {"configured": assistant.configured()}


@router.post("/assistant/chat")
def assistant_chat(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    if not assistant.configured():
        raise AppError(503, "The assistant is not connected yet.", "assistant_not_configured")
    # A daily cap per person keeps the AI bill bounded. Only the fact of a question is stored.
    today = local_today(db)
    start, end = utc_bounds_for_local_dates(db, today, today)
    used = db.scalar(
        select(func.count(AuditLog.id)).where(
            AuditLog.user_id == user.id, AuditLog.action == ACTION,
            AuditLog.created_at >= start, AuditLog.created_at < end,
        )
    )
    if used >= settings.assistant_daily_limit:
        raise AppError(429, "You have reached today's question limit.", "assistant_limit")
    record_audit(db, user.id, ACTION, "assistant", None, request=request)
    db.commit()
    reply, proposed = assistant.answer(db, user, [message.model_dump() for message in payload.messages])
    return {"reply": reply, "actions": proposed}
