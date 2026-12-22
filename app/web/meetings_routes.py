import json
import uuid
from datetime import date, time, timedelta
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_db
from app.config import settings
from app.core.alert_emails import send_meeting_recap
from app.core import ical, meeting_session
from app.core.meeting_emails import calendar_file, send_meeting_cancelled, send_meeting_invites
from app.core.org_time import local_to_utc, to_local, tz_of
from app.models import Meeting, MeetingStatus, Todo, TodoStatus, User
from app.web.deeplinks import parse_enum, resolve_scope
from app.web.deps import get_current_user_web, get_team_context
from app.web.team_context import TeamContext
from app.web.templates import templates

router = APIRouter(prefix="/meetings")


def _meetings_query(team_ids: list[uuid.UUID]):
    return (
        select(Meeting)
        .where(Meeting.team_id.in_(team_ids))
        .options(joinedload(Meeting.team))
        .order_by(Meeting.scheduled_start.desc())
    )


def _query_date(value: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


@router.get("")
def list_meetings(
    request: Request,
    status: Optional[str] = None,
    from_: Optional[str] = Query(default=None, alias="from"),
    to: Optional[str] = None,
    team: Optional[str] = None,
    focus: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    # ?status= ?from=YYYY-MM-DD ?to=YYYY-MM-DD (days, in the organization's time
    # zone, both included) ?team= narrow the list; ?focus= highlights one meeting
    # (see app/web/deeplinks.py and app/core/links.py).
    scope = resolve_scope(db, team_ctx, Meeting, team, focus)
    query = _meetings_query(scope.team_ids)
    tz = tz_of(current_user.organization.timezone)
    if (wanted := parse_enum(MeetingStatus, status)) is not None:
        query = query.where(Meeting.status == wanted)
        scope.filters.append(f"Status: {wanted.value.replace('_', ' ')}")
    if (first := _query_date(from_)) is not None:
        query = query.where(Meeting.scheduled_start >= local_to_utc(first, time.min, tz))
        scope.filters.append(f"From: {first.isoformat()}")
    if (last := _query_date(to)) is not None:
        query = query.where(
            Meeting.scheduled_start < local_to_utc(last + timedelta(days=1), time.min, tz)
        )
        scope.filters.append(f"To: {last.isoformat()}")
    meetings = db.scalars(query).unique().all()
    default_team = team_ctx.default_team(current_user.team_id)
    return scope.finish(templates.TemplateResponse(
        request,
        "meetings/list.html",
        {
            "current_user": current_user,
            "filters": scope.filters,
            "meetings": meetings,
            "teams": team_ctx.teams,
            "default_team_id": default_team.id if default_team else None,
            "admin_teams": team_ctx.admin_teams,
            "tz": tz,
        },
    ))


MIN_MINUTES, MAX_MINUTES = 15, 480


def _slot(day: date, at: time, duration_minutes: int, location: str, user: User):
    """(start in UTC, length, location) from the form, which is in the organization's zone."""
    if not MIN_MINUTES <= duration_minutes <= MAX_MINUTES:
        raise HTTPException(status_code=422, detail="A meeting runs 15 minutes to 8 hours.")
    location = location.strip()
    if len(location) > 255 or "\n" in location or "\r" in location:
        raise HTTPException(status_code=422, detail="Location must be one short line.")
    start = local_to_utc(day, at, tz_of(user.organization.timezone))
    return start, duration_minutes, location or None


def _get_meeting(db: Session, meeting_id: uuid.UUID, team_ctx: TeamContext) -> Meeting:
    meeting = db.scalar(_meetings_query(team_ctx.team_ids).where(Meeting.id == meeting_id))
    if meeting is None:
        raise HTTPException(status_code=404)
    return meeting


def _row_response(request: Request, current_user: User, meeting: Meeting, template: str = "meetings/_row.html"):
    return templates.TemplateResponse(
        request,
        template,
        {
            "current_user": current_user,
            "meeting": meeting,
            "tz": tz_of(current_user.organization.timezone),
        },
    )


@router.post("")
def create_meeting(
    request: Request,
    background_tasks: BackgroundTasks,
    team_id: uuid.UUID = Form(...),
    day: date = Form(...),
    at: time = Form(...),
    duration_minutes: int = Form(90),
    location: str = Form(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    team_ctx.require_admin(team_id)
    team = team_ctx.get_team(team_id)
    start, minutes, where = _slot(day, at, duration_minutes, location, current_user)
    if start <= meeting_session.now_utc():
        raise HTTPException(status_code=422, detail="Pick a time in the future.")
    meeting = Meeting(team_id=team.id, scheduled_start=start, duration_minutes=minutes, location=where)
    db.add(meeting)
    db.commit()
    if settings.email_enabled:
        background_tasks.add_task(send_meeting_invites, meeting.id, meeting.ical_sequence)
    return _row_response(request, current_user, _get_meeting(db, meeting.id, team_ctx))


@router.get("/{meeting_id}")
def get_meeting_row(
    request: Request,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    return _row_response(request, current_user, _get_meeting(db, meeting_id, team_ctx))


@router.get("/{meeting_id}/edit")
def edit_meeting_form(
    request: Request,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.status != MeetingStatus.SCHEDULED:
        raise HTTPException(status_code=409, detail="Only a scheduled meeting can be changed.")
    return _row_response(request, current_user, meeting, "meetings/_edit.html")


@router.put("/{meeting_id}")
def update_meeting(
    request: Request,
    background_tasks: BackgroundTasks,
    meeting_id: uuid.UUID,
    day: date = Form(...),
    at: time = Form(...),
    duration_minutes: int = Form(90),
    location: str = Form(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.status != MeetingStatus.SCHEDULED:
        raise HTTPException(status_code=409, detail="Only a scheduled meeting can be changed.")
    start, minutes, where = _slot(day, at, duration_minutes, location, current_user)
    changed = (start, minutes, where) != (meeting.scheduled_start, meeting.duration_minutes, meeting.location)
    if changed:
        if start <= meeting_session.now_utc():
            raise HTTPException(status_code=422, detail="Pick a time in the future.")
        meeting.scheduled_start, meeting.duration_minutes, meeting.location = start, minutes, where
        # Calendars treat a higher SEQUENCE on the same UID as "this replaces what you have".
        meeting.ical_sequence += 1
    db.commit()
    if changed and settings.email_enabled:
        background_tasks.add_task(send_meeting_invites, meeting_id, meeting.ical_sequence)
    db.expire_all()
    return _row_response(request, current_user, _get_meeting(db, meeting_id, team_ctx))


@router.post("/{meeting_id}/cancel")
def cancel_meeting(
    request: Request,
    background_tasks: BackgroundTasks,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.status != MeetingStatus.SCHEDULED:
        raise HTTPException(status_code=409, detail="Only a scheduled meeting can be cancelled.")
    meeting.status = MeetingStatus.CANCELED
    meeting.ical_sequence += 1
    db.commit()
    if settings.email_enabled:
        background_tasks.add_task(send_meeting_cancelled, meeting_id, meeting.ical_sequence)
    db.expire_all()
    return _row_response(request, current_user, _get_meeting(db, meeting_id, team_ctx))


@router.get("/{meeting_id}/calendar.ics")
def meeting_calendar_file(
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """The meeting as a calendar event to add to your own calendar."""
    meeting = _get_meeting(db, meeting_id, team_ctx)
    method = ical.CANCEL if meeting.status == MeetingStatus.CANCELED else ical.PUBLISH
    return Response(
        calendar_file(meeting, meeting.team, method),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="meeting.ics"'},
    )


@router.delete("/{meeting_id}")
def delete_meeting(
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    # Any of the user's teams, not just the current one (see scorecard_routes).
    meeting = db.scalar(_meetings_query(team_ctx.team_ids).where(Meeting.id == meeting_id))
    if meeting is None:
        raise HTTPException(status_code=404)
    team_ctx.require_admin(meeting.team_id)
    if meeting.status == MeetingStatus.IN_PROGRESS:
        raise HTTPException(status_code=409, detail="Finish the running meeting first.")
    db.delete(meeting)
    db.commit()
    return Response(status_code=200)


# --- Recap page: how the meeting went, and the decisions the team kept ----------

MAX_NOTES = 10_000


def _time_of_day(moment, tz) -> str:
    local = to_local(moment, tz)
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def _recap_steps(meeting: Meeting, tz) -> list[dict]:
    """Per step: time used against the time allotted, and the clock times it ran."""
    now = meeting_session.now_utc()
    steps = []
    for i, (label, _url, minutes) in enumerate(meeting_session.STEPS):
        used = meeting_session.elapsed(meeting, i, now)
        windows = [
            f"{_time_of_day(r.started_at, tz)} – {_time_of_day(r.ended_at, tz) if r.ended_at else 'now'}"
            for r in meeting.step_runs
            if r.step == i
        ]
        steps.append(
            {
                "label": label,
                "allotted": minutes * 60,
                "used": used,
                "over": used > minutes * 60,
                "windows": windows,
            }
        )
    return steps


def _notes_response(request: Request, meeting: Meeting, team_ctx: TeamContext, saved: bool = False):
    return templates.TemplateResponse(
        request,
        "meetings/_notes.html",
        {"meeting": meeting, "can_admin": team_ctx.can_admin(meeting.team_id), "saved": saved},
    )


@router.get("/{meeting_id}/recap")
def meeting_recap(
    request: Request,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    if meeting.started_at is None:
        raise HTTPException(status_code=404, detail="This meeting hasn't been held.")
    tz = tz_of(current_user.organization.timezone)
    steps = _recap_steps(meeting, tz)
    return templates.TemplateResponse(
        request,
        "meetings/recap.html",
        {
            "current_user": current_user,
            "meeting": meeting,
            "tz": tz,
            "steps": steps,
            "total_used": sum(s["used"] for s in steps),
            "total_allotted": meeting_session.TOTAL_SECONDS,
            "can_admin": team_ctx.can_admin(meeting.team_id),
            "saved": False,
        },
    )


@router.post("/{meeting_id}/notes")
def save_meeting_notes(
    request: Request,
    meeting_id: uuid.UUID,
    notes: str = Form(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.started_at is None:
        raise HTTPException(status_code=404, detail="This meeting hasn't been held.")
    notes = notes.replace("\r\n", "\n").strip()
    if len(notes) > MAX_NOTES:
        raise HTTPException(status_code=422, detail=f"Notes can be up to {MAX_NOTES:,} characters.")
    meeting.decisions = notes or None
    db.commit()
    return _notes_response(request, meeting, team_ctx, saved=True)


# --- Running a meeting from the sidebar --------------------------------------
# Admins of the team only. Each endpoint answers with the re-rendered sidebar nav (which
# htmx swaps over #site-nav); when a step was started it also asks the browser
# to open that step's page (see static/meeting.js), leaving the rail in place.

def _session_response(
    request: Request,
    db: Session,
    current_user: User,
    meeting,
    go_to_step: int | None = None,
):
    now = meeting_session.now_utc()
    request.state.meeting_session = (
        meeting_session.view(meeting, now) if meeting.status == MeetingStatus.IN_PROGRESS else None
    )
    current_url = request.headers.get("HX-Current-URL", "")
    response = templates.TemplateResponse(
        request,
        "_nav.html",
        {"current_user": current_user, "nav_path": urlparse(current_url).path or "/"},
    )
    if go_to_step is not None:
        response.headers["HX-Trigger"] = json.dumps(
            {"meetingNavigate": meeting_session.step_url(go_to_step)}
        )
    return response


def _admin_session(db: Session, current_user: User, team_ctx: TeamContext):
    """The team's running meeting, for an admin of that team acting on it."""
    if team_ctx.current is None:
        raise HTTPException(status_code=400, detail="Pick a team first.")
    team_ctx.require_admin(team_ctx.current.id)
    meeting = meeting_session.active_meeting(db, team_ctx.current.id)
    if meeting is None:
        raise HTTPException(status_code=409, detail="No meeting is running.")
    return meeting


@router.get("/session/start-confirm")
def start_confirm(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """The modal shown before Start: which team and meeting, and that the clock runs at once."""
    if team_ctx.current is None:
        raise HTTPException(status_code=400, detail="Pick a team first.")
    team_ctx.require_admin(team_ctx.current.id)
    if meeting_session.active_meeting(db, team_ctx.current.id) is not None:
        raise HTTPException(status_code=409, detail="A meeting is already running.")
    planned = meeting_session.scheduled_for_today(db, team_ctx.current.id, meeting_session.now_utc())
    return templates.TemplateResponse(
        request,
        "meetings/_start_confirm.html",
        {
            "team": team_ctx.current,
            "planned": planned,
            "tz": tz_of(current_user.organization.timezone),
            "steps": meeting_session.STEPS,
            "total_minutes": meeting_session.TOTAL_SECONDS // 60,
        },
    )


@router.post("/session/start")
def start_session(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    if team_ctx.current is None:
        raise HTTPException(status_code=400, detail="Pick a team first.")
    team_ctx.require_admin(team_ctx.current.id)
    meeting = meeting_session.start(db, team_ctx.current.id, meeting_session.now_utc())
    db.commit()
    db.refresh(meeting)
    return _session_response(request, db, current_user, meeting, go_to_step=meeting.running_step)


def _step_action(action, request, step, db, current_user, team_ctx):
    meeting = _admin_session(db, current_user, team_ctx)
    try:
        started = action(meeting, step, meeting_session.now_utc())
    except meeting_session.SessionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    db.refresh(meeting)
    return _session_response(request, db, current_user, meeting, go_to_step=started)


@router.post("/session/steps/{step}/toggle")
def toggle_step(
    request: Request,
    step: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    def action(meeting, step, now):
        return step if meeting_session.toggle(meeting, step, now) else None

    return _step_action(action, request, step, db, current_user, team_ctx)


@router.post("/session/steps/{step}/stop")
def stop_step(
    request: Request,
    step: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    return _step_action(meeting_session.stop_step, request, step, db, current_user, team_ctx)


@router.post("/session/stop")
def stop_session(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _admin_session(db, current_user, team_ctx)
    meeting_session.stop(meeting, meeting_session.now_utc())
    db.commit()
    db.refresh(meeting)
    return _session_response(request, db, current_user, meeting)


@router.post("/session/resume")
def resume_session(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _admin_session(db, current_user, team_ctx)
    try:
        step = meeting_session.resume(meeting, meeting_session.now_utc())
    except meeting_session.SessionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    db.refresh(meeting)
    return _session_response(request, db, current_user, meeting, go_to_step=step)


@router.get("/session/finish-recap")
def finish_recap(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """The modal shown before Finish: the team's still-open to-dos, as a last check."""
    meeting = _admin_session(db, current_user, team_ctx)
    todos = db.scalars(
        select(Todo)
        .where(Todo.team_id == meeting.team_id, Todo.status == TodoStatus.OPEN)
        .options(joinedload(Todo.owner))
        .order_by(Todo.due_date.is_(None), Todo.due_date, Todo.title)
    ).unique().all()
    return templates.TemplateResponse(
        request, "meetings/_finish_recap.html", {"current_user": current_user, "todos": todos}
    )


@router.post("/session/finish")
def finish_session(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _admin_session(db, current_user, team_ctx)
    try:
        meeting_session.finish(meeting, meeting_session.now_utc())
    except meeting_session.SessionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    if settings.email_enabled:
        background_tasks.add_task(send_meeting_recap, meeting.id)
    db.refresh(meeting)
    return _session_response(request, db, current_user, meeting)
