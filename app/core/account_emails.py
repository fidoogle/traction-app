"""The emails about getting into an account. Called from background tasks so
a slow mail relay never holds up the page, and so a request for someone else's
address takes the same time whether or not it sends anything.

Each attempt is recorded like other emails, so a failure shows on the Settings
page instead of only in the server log."""

import uuid
from typing import Optional

from app.config import settings
from app.core.email import SendResult, render_email, send_email
from app.core.password_tokens import LIFETIME, RESET, WELCOME
from app.db import SessionLocal
from app.models import NotificationLog


def _hours(purpose: str) -> int:
    return int(LIFETIME[purpose].total_seconds() // 3600)


def _record(user_id: Optional[uuid.UUID], key: str, result: SendResult) -> SendResult:
    if user_id is not None:
        with SessionLocal() as db:
            db.add(
                NotificationLog(
                    user_id=user_id,
                    key=key,
                    subject=uuid.uuid4().hex,  # each request is its own email
                    status="sent" if result.ok else "failed",
                    error=None if result.ok else result.error[:500],
                )
            )
            db.commit()
    return result


def send_welcome_email(
    to: str, name: str, token: str, invited_by: str, user_id: Optional[uuid.UUID] = None
) -> SendResult:
    link = settings.absolute_url(f"/set-password/{token}")
    text, html = render_email(
        "welcome", name=name, link=link, invited_by=invited_by, email=to, hours=_hours(WELCOME),
        always_on=True,
    )
    return _record(user_id, "account_welcome", send_email(to, "Your Traction account", text, html))


def send_reset_email(
    to: str, name: str, token: str, user_id: Optional[uuid.UUID] = None
) -> SendResult:
    link = settings.absolute_url(f"/set-password/{token}")
    text, html = render_email("password_reset", name=name, link=link, hours=_hours(RESET), always_on=True)
    return _record(user_id, "password_reset", send_email(to, "Reset your Traction password", text, html))
