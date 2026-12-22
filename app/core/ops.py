"""The admin's "how the app is running" strip on the Dashboard: AI use against the monthly
budget, and email that failed to send. Counts only, for the admin's own organization."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.chat import store
from app.config import settings
from app.models import AiUsage, NotificationLog, User

KIND_LABELS = {"chat": "Chat", "briefing": "Dashboard briefings", "prep": "Meeting prep", "recap": "Meeting recaps"}
WARN_AT = 0.8  # the budget bar turns to a warning at this share used


@dataclass
class AiStrip:
    configured: bool
    tokens: int = 0
    last_month_tokens: int = 0
    budget: int = 0  # 0 = no monthly cap
    calls: int = 0
    people: int = 0
    by_kind: list[tuple[str, int]] = field(default_factory=list)

    @property
    def share(self) -> Optional[float]:
        return self.tokens / self.budget if self.budget else None

    @property
    def warn(self) -> bool:
        return self.share is not None and self.share >= WARN_AT


@dataclass
class EmailStrip:
    configured: bool
    sent_24h: int = 0
    failed_24h: int = 0
    failed_7d: int = 0


@dataclass
class Ops:
    ai: AiStrip
    email: EmailStrip


def _ai(db: Session, org_id) -> AiStrip:
    start = store.month_start()
    previous = (start - timedelta(days=1)).replace(day=1)
    total = (AiUsage.input_tokens + AiUsage.output_tokens + AiUsage.cache_read_tokens
             + AiUsage.cache_write_tokens)
    rows = db.execute(
        select(AiUsage.kind, func.sum(total), func.count())
        .where(AiUsage.org_id == org_id, AiUsage.created_at >= start)
        .group_by(AiUsage.kind)
    ).all()
    people = db.scalar(
        select(func.count(func.distinct(AiUsage.user_id))).where(
            AiUsage.org_id == org_id, AiUsage.created_at >= start
        )
    )
    by_kind = sorted(((KIND_LABELS.get(k, k), int(t or 0)) for k, t, _ in rows), key=lambda r: -r[1])
    return AiStrip(
        configured=settings.chat_configured,
        tokens=sum(t for _, t in by_kind),
        last_month_tokens=store.tokens_in_month(db, org_id, previous, start),
        budget=settings.chat_monthly_token_budget,
        calls=sum(c for _, _, c in rows),
        people=people or 0,
        by_kind=by_kind,
    )


def _email(db: Session, org_id) -> EmailStrip:
    now = datetime.now(timezone.utc)

    def count(status: str, since: datetime) -> int:
        return db.scalar(
            select(func.count())
            .select_from(NotificationLog)
            .join(User, User.id == NotificationLog.user_id)
            .where(User.org_id == org_id, NotificationLog.status == status, NotificationLog.created_at >= since)
        ) or 0

    return EmailStrip(
        configured=settings.email_enabled,
        sent_24h=count("sent", now - timedelta(hours=24)),
        failed_24h=count("failed", now - timedelta(hours=24)),
        failed_7d=count("failed", now - timedelta(days=7)),
    )


def build_ops(db: Session, user: User) -> Ops:
    return Ops(ai=_ai(db, user.org_id), email=_email(db, user.org_id))
