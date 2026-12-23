import json
import threading
import uuid
from datetime import date, time, timedelta
from typing import Optional
from urllib.parse import urlparse

from fastapi.concurrency import run_in_threadpool
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_db
from app.config import settings
from app.core.alert_emails import send_meeting_recap
from app.core import ical, meeting_recap, meeting_session, stt, transcript as transcripts
from app.core.meeting_emails import calendar_file, send_meeting_cancelled, send_meeting_invites
from app.core.org_time import local_to_utc, to_local, tz_of
from app.models import Meeting, MeetingStatus, Todo, TodoStatus, User
from app.models.meeting_proposal import ACCEPTED, DISMISSED, PENDING
from app.web import meeting_actions
from app.web.deeplinks import parse_enum, resolve_scope
from app.web.deps import get_current_user_web, get_team_context
from app.web.team_context import TeamContext
from app.web.templates import step_clock, templates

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


def _ai_card(
    request: Request, meeting: Meeting, current_user: User, team_ctx: TeamContext, **extra
):
    """The AI recap card (#meeting-ai) on the recap page, in whatever state `extra` says."""
    tz = tz_of(current_user.organization.timezone)
    context = {
        "meeting": meeting,
        "summary": meeting.summary,
        "can_admin": team_ctx.can_admin(meeting.team_id),
        "ai_on": settings.chat_configured,
        "can_make": meeting.status == MeetingStatus.COMPLETED,
        "tz": tz,
        "step_labels": [label for label, _url, _minutes in meeting_session.STEPS],
        "start_default": to_local(meeting.started_at, tz).strftime("%H:%M:%S"),
        "error": None,
        "preview": None,
        "editing": False,
        "replacing": False,
        **_proposals_context(meeting, team_ctx),
        "oob_proposals": True,   # the suggestions card is refreshed along with it
        **extra,
    }
    return templates.TemplateResponse(request, "meetings/_ai_recap.html", context)


def _proposals_context(meeting: Meeting, team_ctx: TeamContext, error: Optional[str] = None) -> dict:
    """What the suggestions card (#meeting-proposals) needs. Team admins see the open ones to act on;
    everyone on the team sees what was accepted, which is the meeting's list of action items."""
    from app.core.digest import current_quarter

    today = to_local(meeting.started_at or meeting.scheduled_start, tz_of(meeting.team.organization.timezone)).date()
    return {
        "meeting": meeting,
        "can_admin": team_ctx.can_admin(meeting.team_id),
        "pending": [p for p in meeting.proposals if p.status == PENDING],
        "accepted": [p for p in meeting.proposals if p.status == ACCEPTED],
        "dismissed_count": sum(1 for p in meeting.proposals if p.status == DISMISSED),
        "people": sorted(meeting.team.members, key=lambda u: u.name),
        "default_quarter": current_quarter(today),
        "step_labels": [label for label, _url, _minutes in meeting_session.STEPS],
        "proposal_error": error,
    }


def _proposals_card(request: Request, meeting: Meeting, team_ctx: TeamContext, error: Optional[str] = None):
    return templates.TemplateResponse(
        request, "meetings/_proposals.html", _proposals_context(meeting, team_ctx, error)
    )


@router.get("/{meeting_id}/recap")
def recap_page(
    request: Request,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    return _recap_page(request, meeting, current_user, team_ctx)


def _recap_page(request: Request, meeting: Meeting, current_user: User, team_ctx: TeamContext, **extra):
    """The whole recap page, with the AI card in whatever state `extra` says (e.g. a preview)."""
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
            "ai_on": settings.chat_configured,
            "can_make": meeting.status == MeetingStatus.COMPLETED,
            "summary": meeting.summary,
            "step_labels": [label for label, _url, _minutes in meeting_session.STEPS],
            "start_default": to_local(meeting.started_at, tz).strftime("%H:%M:%S"),
            "error": None,
            "preview": None,
            "editing": False,
            "replacing": False,
            **_proposals_context(meeting, team_ctx),
            **extra,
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


# --- AI recap from an uploaded transcript (the transcript is never stored) ---------------------


def _recap_meeting(db: Session, meeting_id: uuid.UUID, team_ctx: TeamContext) -> Meeting:
    """A finished meeting of a team the person administers, with the AI switched on."""
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.started_at is None or meeting.status != MeetingStatus.COMPLETED:
        raise HTTPException(status_code=409, detail="Finish the meeting before making its recap.")
    return meeting


async def _read_text(file: Optional[UploadFile], pasted: str) -> str:
    """The upload's text if there is one, else the pasted text. Held in memory only."""
    if file is not None and file.filename:
        return transcripts.decode(await file.read(transcripts.MAX_BYTES + 1))
    return pasted


@router.post("/{meeting_id}/recap/preview")
async def recap_preview(
    request: Request,
    meeting_id: uuid.UUID,
    file: Optional[UploadFile] = File(default=None),
    pasted: str = Form(default=""),
    starts_at: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Read the upload and show what will be sent. Nothing goes to the AI yet."""
    meeting = _recap_meeting(db, meeting_id, team_ctx)
    if not settings.chat_configured:
        return _ai_card(request, meeting, current_user, team_ctx, error="The AI service isn't set up.")
    tz = tz_of(current_user.organization.timezone)
    try:
        text = await _read_text(file, pasted)
        parsed = transcripts.parse(text)
        start = meeting_recap.recording_start(meeting, tz, starts_at)
    except (transcripts.TranscriptError, meeting_recap.RecapError) as exc:
        return _ai_card(request, meeting, current_user, team_ctx, error=str(exc), replacing=True)
    preview = _preview_of(meeting, parsed, text, starts_at, start)
    return _ai_card(request, meeting, current_user, team_ctx, preview=preview, replacing=True)


def _preview_of(meeting: Meeting, parsed, text: str, starts_at: str, start) -> dict:
    # The text goes back to the browser in the preview form so that confirming sends it
    # once more; the server keeps nothing.
    return {
        "fmt": parsed.fmt,
        "words": parsed.words,
        "lines": len(parsed.lines),
        "timestamped": parsed.timestamped,
        "duration": step_clock(int(parsed.duration)) if parsed.duration else None,
        "alignment": meeting_recap.alignment(parsed, meeting, start),
        "text": text,
        "starts_at": starts_at,
        "has_runs": bool(meeting.step_runs),
    }


@router.post("/{meeting_id}/recap/recorded")
def recap_recorded(
    request: Request,
    meeting_id: uuid.UUID,
    transcript: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """The text the recorder gathered, handed over from the recording device. Answers with the
    whole recap page showing the usual preview; nothing goes to the AI until it is confirmed."""
    meeting = _recap_meeting(db, meeting_id, team_ctx)
    if not settings.chat_configured:
        raise HTTPException(status_code=409, detail="The AI service isn't set up.")
    tz = tz_of(current_user.organization.timezone)
    try:
        parsed = transcripts.parse(transcript)
        # The recorder times its lines from the meeting's start, so no nudging is needed.
        start = meeting_recap.recording_start(meeting, tz, "")
    except (transcripts.TranscriptError, meeting_recap.RecapError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    preview = _preview_of(meeting, parsed, transcript, "", start)
    return _recap_page(request, meeting, current_user, team_ctx, preview=preview, replacing=True)


@router.post("/{meeting_id}/recap/generate")
def recap_generate(
    request: Request,
    meeting_id: uuid.UUID,
    transcript: str = Form(...),
    starts_at: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Send the previewed transcript to the AI, once, and keep only the recap it writes."""
    meeting = _recap_meeting(db, meeting_id, team_ctx)
    tz = tz_of(current_user.organization.timezone)
    try:
        parsed = transcripts.parse(transcript)
        start = meeting_recap.recording_start(meeting, tz, starts_at)
        meeting_recap.make(db, current_user, meeting, parsed, start, tz)
    except (transcripts.TranscriptError, meeting_recap.RecapError) as exc:
        return _ai_card(request, meeting, current_user, team_ctx, error=str(exc), replacing=True)
    return _ai_card(request, meeting, current_user, team_ctx)


@router.get("/{meeting_id}/recap/ai")
def recap_ai_card(
    request: Request,
    meeting_id: uuid.UUID,
    edit: bool = False,
    replace: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """The card again, in edit mode, in replace mode, or just as it is (to cancel)."""
    meeting = _get_meeting(db, meeting_id, team_ctx)
    if (edit or replace) and not team_ctx.can_admin(meeting.team_id):
        raise HTTPException(status_code=403)
    return _ai_card(request, meeting, current_user, team_ctx,
                    editing=edit and meeting.summary is not None, replacing=replace)


@router.post("/{meeting_id}/recap/ai")
async def recap_ai_save(
    request: Request,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Save an admin's hand edit of the recap."""
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.summary is None:
        raise HTTPException(status_code=404)
    form = await request.form()
    step_texts = {
        i: str(form.get(f"step_{i}", "")) for i in range(len(meeting_session.STEPS))
    }
    try:
        meeting_recap.edit(db, meeting.summary, str(form.get("summary", "")), step_texts, str(form.get("decisions", "")))
    except meeting_recap.RecapError as exc:
        return _ai_card(request, meeting, current_user, team_ctx, error=str(exc), editing=True)
    return _ai_card(request, meeting, current_user, team_ctx)


@router.post("/{meeting_id}/recap/ai/delete")
def recap_ai_delete(
    request: Request,
    meeting_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    if meeting.summary is not None:
        db.delete(meeting.summary)
        # The suggestions nobody acted on go with it; what was accepted stays as the record.
        for p in list(meeting.proposals):
            if p.status != ACCEPTED:
                meeting.proposals.remove(p)
        db.commit()
        db.refresh(meeting)
    return _ai_card(request, meeting, current_user, team_ctx)


def _proposal(meeting: Meeting, proposal_id: uuid.UUID):
    found = next((p for p in meeting.proposals if p.id == proposal_id), None)
    if found is None:
        raise HTTPException(status_code=404)
    return found


@router.post("/{meeting_id}/proposals/{proposal_id}/accept")
def accept_proposal(
    request: Request,
    background_tasks: BackgroundTasks,
    meeting_id: uuid.UUID,
    proposal_id: uuid.UUID,
    title: str = Form(default=""),
    owner_id: str = Form(default=""),
    due_date: str = Form(default=""),
    quarter: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Do what the AI suggested (create the record, close it, change the status) as this admin."""
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    proposal = _proposal(meeting, proposal_id)
    error = None
    try:
        meeting_actions.accept(db, proposal, meeting, current_user, team_ctx, background_tasks,
                               title=title, owner_id=owner_id, due_date=due_date, quarter=quarter)
    except meeting_actions.ProposalError as exc:
        error = str(exc)
    db.refresh(meeting)
    return _proposals_card(request, meeting, team_ctx, error)


@router.post("/{meeting_id}/proposals/{proposal_id}/dismiss")
def dismiss_proposal(
    request: Request,
    meeting_id: uuid.UUID,
    proposal_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    meeting = _get_meeting(db, meeting_id, team_ctx)
    team_ctx.require_admin(meeting.team_id)
    error = None
    try:
        meeting_actions.dismiss(db, _proposal(meeting, proposal_id), current_user)
    except meeting_actions.ProposalError as exc:
        error = str(exc)
    db.refresh(meeting)
    return _proposals_card(request, meeting, team_ctx, error)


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


# --- Recording the meeting from the browser ------------------------------------
# See PLAN-MEETING-TRANSCRIBE.md. Audio comes in a segment at a time, is forwarded to the
# speech-to-text service from memory, and the words go straight back. Nothing is kept here.

_segments: dict[uuid.UUID, int] = {}
_segments_lock = threading.Lock()


def _count_segment(meeting_id: uuid.UUID) -> None:
    """A per-process safety net on how much audio one meeting can send."""
    with _segments_lock:
        if _segments.get(meeting_id, 0) >= settings.stt_max_segments_per_meeting:
            raise HTTPException(status_code=429, detail="This meeting has reached the recording limit.")
        _segments[meeting_id] = _segments.get(meeting_id, 0) + 1
        if len(_segments) > 200:  # forget old meetings
            for key in list(_segments)[:100]:
                _segments.pop(key, None)


@router.get("/session/recorder")
def recorder_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """The recorder: a big button, a level meter and the hand-off to the recap. Made for a phone
    on the table, and fine on a laptop in a second tab."""
    if team_ctx.current is None:
        raise HTTPException(status_code=400, detail="Pick a team first.")
    team_ctx.require_admin(team_ctx.current.id)
    meeting = meeting_session.active_meeting(db, team_ctx.current.id)
    now = meeting_session.now_utc()
    return templates.TemplateResponse(
        request,
        "meetings/recorder.html",
        {
            "current_user": current_user,
            "team": team_ctx.current,
            "meeting": meeting,
            "stt_on": settings.stt_configured,
            "ai_on": settings.chat_configured,
            "now_ms": int(now.timestamp() * 1000),
            "started_ms": int(meeting.started_at.timestamp() * 1000) if meeting and meeting.started_at else 0,
        },
    )


@router.post("/session/audio")
async def recorder_audio(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """One recorded segment in, its words out. The body is the raw audio."""
    if not settings.stt_configured:
        raise HTTPException(status_code=409, detail="Recording isn't set up.")
    meeting = _admin_session(db, current_user, team_ctx)
    content_type = request.headers.get("content-type", "")
    if not stt.supported(content_type):
        raise HTTPException(status_code=415, detail="That audio format isn't supported.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > stt.MAX_BYTES:
        raise HTTPException(status_code=413, detail="That audio segment is too large.")
    audio = await request.body()
    if len(audio) > stt.MAX_BYTES:
        raise HTTPException(status_code=413, detail="That audio segment is too large.")
    if not audio:
        return {"text": ""}
    _count_segment(meeting.id)
    try:
        text = await run_in_threadpool(stt.transcribe, audio, content_type)
    except stt.SttError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return {"text": text}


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
