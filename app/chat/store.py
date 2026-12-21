"""Saving and reading chat threads, and the limits on using them.

Every function takes the user's id and filters on it: a thread belongs to the person who
started it, and nobody else (not even an administrator) can read it through this module.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import AiUsage, ChatMessage, ChatThread

MAX_QUESTION_CHARS = 4000
MAX_QUESTIONS_PER_THREAD = 40
TITLE_CHARS = 60


class ChatLimit(Exception):
    """A limit was reached. The message is shown to the person."""


def get_thread(db: Session, user_id: uuid.UUID, thread_id: uuid.UUID) -> Optional[ChatThread]:
    return db.scalar(
        select(ChatThread).where(ChatThread.id == thread_id, ChatThread.user_id == user_id)
    )


def list_threads(db: Session, user_id: uuid.UUID, limit: int = 30) -> list[ChatThread]:
    return list(
        db.scalars(
            select(ChatThread)
            .where(ChatThread.user_id == user_id)
            .order_by(ChatThread.updated_at.desc())
            .limit(limit)
        )
    )


def messages_of(db: Session, thread_id: uuid.UUID) -> list[ChatMessage]:
    return list(
        db.scalars(
            select(ChatMessage).where(ChatMessage.thread_id == thread_id).order_by(ChatMessage.seq)
        )
    )


def add_message(
    db: Session, thread: ChatThread, kind: str, role: str, content: list[Any], **usage: Any
) -> ChatMessage:
    seq = (db.scalar(select(func.max(ChatMessage.seq)).where(ChatMessage.thread_id == thread.id)) or 0) + 1
    message = ChatMessage(thread_id=thread.id, seq=seq, kind=kind, role=role, content=content, **usage)
    db.add(message)
    thread.updated_at = datetime.now(timezone.utc)
    db.flush()
    return message


def new_thread(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, first_question: str) -> ChatThread:
    title = " ".join(first_question.split())[:TITLE_CHARS] or "New chat"
    thread = ChatThread(org_id=org_id, user_id=user_id, title=title)
    db.add(thread)
    db.flush()
    return thread


def delete_thread(db: Session, user_id: uuid.UUID, thread_id: uuid.UUID) -> bool:
    result = db.execute(
        delete(ChatThread).where(ChatThread.id == thread_id, ChatThread.user_id == user_id)
    )
    return result.rowcount > 0


def prune_old_threads(db: Session, days: int) -> int:
    """Delete threads not touched for `days` days (messages go with them)."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return db.execute(delete(ChatThread).where(ChatThread.updated_at < cutoff)).rowcount


# --- Limits ---------------------------------------------------------------------------


def month_start(now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def record_usage(
    db: Session, org_id: uuid.UUID, user_id: Optional[uuid.UUID], kind: str, model: str,
    usage: dict[str, int],
) -> None:
    """Remember one AI call's token counts (add to the caller's transaction)."""
    db.add(
        AiUsage(
            org_id=org_id, user_id=user_id, kind=kind, model=model or "",
            input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
            cache_read_tokens=usage.get("cache_read_tokens", 0),
            cache_write_tokens=usage.get("cache_write_tokens", 0),
        )
    )


def tokens_in_month(db: Session, org_id: uuid.UUID, start: datetime, end: Optional[datetime] = None) -> int:
    query = select(
        func.coalesce(
            func.sum(AiUsage.input_tokens + AiUsage.output_tokens + AiUsage.cache_read_tokens
                     + AiUsage.cache_write_tokens),
            0,
        )
    ).where(AiUsage.org_id == org_id, AiUsage.created_at >= start)
    if end is not None:
        query = query.where(AiUsage.created_at < end)
    return db.scalar(query) or 0


def tokens_this_month(db: Session, org_id: uuid.UUID) -> int:
    """Everything the organization has used this calendar month: chat, briefings and prep."""
    return tokens_in_month(db, org_id, month_start())


def prune_old_usage(db: Session, days: int = 400) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return db.execute(delete(AiUsage).where(AiUsage.created_at < cutoff)).rowcount


def check_limits(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID, thread: Optional[ChatThread]
) -> None:
    """Raise ChatLimit if this person may not ask another question right now."""
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    asked = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .join(ChatThread, ChatMessage.thread_id == ChatThread.id)
        .where(
            ChatThread.user_id == user_id,
            ChatMessage.kind == "question",
            ChatMessage.created_at >= hour_ago,
        )
    )
    if asked >= settings.chat_max_messages_per_user_per_hour:
        raise ChatLimit("You've asked a lot of questions this hour. Please try again a little later.")
    if settings.chat_monthly_token_budget and (
        tokens_this_month(db, org_id) >= settings.chat_monthly_token_budget
    ):
        raise ChatLimit(
            "The chat assistant has used this month's allowance. An administrator can raise it."
        )
    if thread is not None:
        questions = db.scalar(
            select(func.count()).select_from(ChatMessage)
            .where(ChatMessage.thread_id == thread.id, ChatMessage.kind == "question")
        )
        if questions >= MAX_QUESTIONS_PER_THREAD:
            raise ChatLimit("This conversation has got long. Please start a new chat.")


# --- Showing a thread --------------------------------------------------------------------


def _text_of(blocks: list[Any]) -> str:
    return "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")


def display_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """A thread as the drawer shows it: what the person typed, and the assistant's replies
    (a reply that took several lookups is one bubble) with the page links it offered.
    Tool traffic, thinking and the context note are not shown."""
    results: dict[str, dict] = {}
    for m in messages:
        if m.kind == "tool_results":
            for block in m.content:
                if block.get("type") == "tool_result":
                    try:
                        results[block["tool_use_id"]] = json.loads(block.get("content") or "{}")
                    except (ValueError, TypeError):
                        pass
    shown: list[dict[str, Any]] = []
    for m in messages:
        if m.kind == "question":
            texts = [b for b in m.content if b.get("type") == "text"]
            shown.append({"role": "user", "text": texts[-1]["text"] if texts else ""})
        elif m.kind == "assistant":
            if not shown or shown[-1]["role"] != "assistant":
                shown.append({"role": "assistant", "text": "", "links": []})
            bubble = shown[-1]
            text = _text_of(m.content).strip()
            if text:
                bubble["text"] = f"{bubble['text']}\n\n{text}".strip()
            for block in m.content:
                if block.get("type") == "tool_use" and block.get("name") == "open_page":
                    data = results.get(block.get("id"), {})
                    if data.get("url") and not data.get("error"):
                        bubble["links"].append({"url": data["url"], "label": data.get("label", "Open")})
    return shown
