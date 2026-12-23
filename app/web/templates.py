import os
from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates

from app.config import settings
from app.core import meeting_session
from app.core.org_time import format_short, to_local, tz_of
from app.core.scorecard_format import format_goal, format_value, raw_value
from app.models import MAX_MILESTONES
from app.models.enums import status_rank, status_state

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))


def static_version(filename: str) -> str:
    # Cache-busting query param for static assets. Browsers otherwise cache
    # /static/style.css and /static/htmx.min.js aggressively (no build step
    # generates hashed filenames here), so a deploy that changes CSS/JS
    # without changing the URL can silently keep serving stale assets to
    # already-visited browsers. Using mtime means the value only changes
    # when the file actually does, so normal caching still applies between
    # deploys.
    try:
        return str(int(os.path.getmtime(STATIC_DIR / filename)))
    except OSError:
        return "0"


templates.env.globals["static_version"] = static_version
templates.env.globals["format_value"] = format_value
templates.env.globals["format_goal"] = format_goal
templates.env.globals["raw_value"] = raw_value
templates.env.globals["status_rank"] = status_rank
templates.env.globals["status_state"] = status_state
templates.env.globals["MAX_MILESTONES"] = MAX_MILESTONES
# A function, not a value, so it's the date at render time (flags overdue milestones).
templates.env.globals["today"] = date.today
# A function, not a value, so it reflects the settings at render time.
templates.env.globals["tz_of"] = tz_of
templates.env.globals["to_local"] = to_local
templates.env.globals["format_short"] = format_short
templates.env.globals["email_enabled"] = lambda: settings.email_enabled
templates.env.globals["recorder_on"] = lambda: settings.stt_configured and settings.chat_configured


def step_clock(seconds: int) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


templates.env.globals["step_clock"] = step_clock
templates.env.globals["meeting_steps"] = [(label, minutes * 60) for label, _, minutes in meeting_session.STEPS]
