"""Background worker: the emails that go out on a clock, not in reply to a click.

Run as its own container (`python -m app.worker`, see docker-compose.yml). Run
exactly one of it. Every job is safe to repeat - notify() records what it sent -
so a restart or a late start just catches up.
"""

import logging
import signal
import threading
import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import select

from app.chat import store
from app.core import briefing
from app.config import settings
from app.core.alert_emails import alert_delivery_failures, announce_new_issues, send_quarter_reminders
from app.core.digest_emails import digest_due, send_digests
from app.core.due_emails import send_due_todos
from app.core.meeting_emails import send_meeting_reminders
from app.core.org_time import to_local, tz_of
from app.db import SessionLocal
from app.models import Organization

logger = logging.getLogger("app.worker")

TICK_SECONDS = 60
TODO_DUE_HOUR = 7  # local time; the day's To-Do email goes out from here on


@dataclass
class WorkerState:
    """What this process has already done today, to avoid re-checking every tick."""

    todo_due_dates: dict[uuid.UUID, date] = field(default_factory=dict)  # per organization
    digest_weeks: dict[uuid.UUID, str] = field(default_factory=dict)  # week label last sent, per organization
    quarter_dates: dict[uuid.UUID, date] = field(default_factory=dict)  # day last checked, per organization
    failure_alert_dates: dict[uuid.UUID, date] = field(default_factory=dict)  # day admins were last told, per organization
    chat_pruned_on: Optional[date] = None  # day old chat threads were last deleted


def prune_chat(state: WorkerState, now: datetime) -> None:
    """Once a day, delete chat threads nobody has touched for CHAT_RETENTION_DAYS (0 keeps
    all), and Dashboard briefings from earlier days."""
    if state.chat_pruned_on == now.date():
        return
    try:
        with SessionLocal() as db:
            removed = 0
            if settings.chat_retention_days > 0:
                removed = store.prune_old_threads(db, settings.chat_retention_days)
            briefing.prune(db, now.date())
            store.prune_old_usage(db)
            db.commit()
        if removed:
            logger.info("Chat: deleted %d thread(s) older than %d days", removed, settings.chat_retention_days)
        state.chat_pruned_on = now.date()
    except Exception:
        logger.exception("Chat retention job failed; will retry next tick")


def tick(state: WorkerState, now: Optional[datetime] = None) -> None:
    now = now or datetime.now(timezone.utc)
    prune_chat(state, now)  # needs no email settings
    if not settings.email_enabled:
        return

    with SessionLocal() as db:
        orgs = [
            SimpleNamespace(
                id=o.id, timezone=o.timezone, digest_weekday=o.digest_weekday, digest_time=o.digest_time
            )
            for o in db.scalars(select(Organization))
        ]

    # Each organization has its own clock, so "7:00" is 7:00 where they are.
    for org in orgs:
        org_id = org.id
        local = now.astimezone(tz_of(org.timezone))
        if local.hour >= TODO_DUE_HOUR and state.todo_due_dates.get(org_id) != local.date():
            try:
                with SessionLocal() as db:
                    sent = send_due_todos(db, local.date(), org_id)
                logger.info("To-Do due emails for one organization: %d sent", sent)
                state.todo_due_dates[org_id] = local.date()
            except Exception:
                logger.exception("To-Do due job failed; will retry next tick")

        # Quarter start / end reminders to team admins, checked once a day.
        if local.hour >= TODO_DUE_HOUR and state.quarter_dates.get(org_id) != local.date():
            try:
                with SessionLocal() as db:
                    sent = send_quarter_reminders(db, org_id, local.date())
                if sent:
                    logger.info("Quarter reminders: %d sent", sent)
                state.quarter_dates[org_id] = local.date()
            except Exception:
                logger.exception("Quarter reminder job failed; will retry next tick")

        # If emails keep failing, tell the admins who asked to hear (at most once a day).
        if state.failure_alert_dates.get(org_id) != local.date():
            try:
                with SessionLocal() as db:
                    if alert_delivery_failures(db, org_id, now, local.date()):
                        state.failure_alert_dates[org_id] = local.date()
            except Exception:
                logger.exception("Delivery-failure check failed; will retry next tick")

        # The weekly summary: once this week's moment (set by the admin) has passed,
        # until it has gone out. The per-person record stops a second send.
        due, label = digest_due(org, now)
        if due and state.digest_weeks.get(org_id) != label:
            try:
                with SessionLocal() as db:
                    sent = send_digests(db, org_id, to_local(now, tz_of(org.timezone)).date(), label)
                logger.info("Weekly summaries %s: %d sent", label, sent)
                state.digest_weeks[org_id] = label
            except Exception:
                logger.exception("Weekly summary job failed; will retry next tick")

    try:
        with SessionLocal() as db:
            sent = announce_new_issues(db, now)
        if sent:
            logger.info("New-issue alerts: %d sent", sent)
    except Exception:
        logger.exception("New-issue alert job failed; will retry next tick")

    try:
        with SessionLocal() as db:
            sent = send_meeting_reminders(db, now)
        if sent:
            logger.info("Meeting reminders: %d sent", sent)
    except Exception:
        logger.exception("Meeting reminder job failed; will retry next tick")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    logger.info("Worker started (email %s)", "on" if settings.email_enabled else "off - idle")
    state = WorkerState()
    while not stop.is_set():
        tick(state)
        stop.wait(TICK_SECONDS)
    logger.info("Worker stopped")


if __name__ == "__main__":
    main()
