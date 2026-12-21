import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_db
from app.config import settings
from app.core import briefing
from app.core.dashboard import build_dashboard
from app.core.org_time import tz_of
from app.models import Issue, IssueStatus, Meeting, MeetingStatus, Rock, RockStatus
from app.models.user import User
from app.web.deps import get_current_user_web, get_team_context
from app.web.team_context import TeamContext
from app.web.templates import templates

router = APIRouter()


def _view(db, current_user, team_ctx):
    """The teams the page shows, what the Dashboard holds for them, and today's date."""
    team_ids = set(team_ctx.scope_ids)
    scope_teams = [t for t in team_ctx.teams if t.id in team_ids]
    all_teams = team_ctx.current is None
    today = datetime.now(tz_of(current_user.organization.timezone)).date()
    dash = build_dashboard(db, current_user, scope_teams, team_ctx.admin_team_ids, all_teams, today)
    return scope_teams, all_teams, today, dash


def _briefing_context(request, db, current_user, team_ctx, ask=False):
    """Template values for the briefing card. `ask` makes (or remakes) it first."""
    if not settings.chat_configured:
        return {"briefing_on": False, "preps": {}}
    scope_teams, all_teams, today, dash = _view(db, current_user, team_ctx)
    if not scope_teams:
        return {"briefing_on": False, "preps": {}}
    key = briefing.scope_key(current_user, scope_teams, team_ctx.admin_team_ids, all_teams)
    row = briefing.get_today(db, current_user, key, today)
    error = None
    shown = briefing.display(row) if row else None
    if ask and (row is None or shown.can_refresh):
        tz = tz_of(current_user.organization.timezone)
        facts, urls = briefing.build_facts(db, current_user, dash, scope_teams, all_teams, today, tz)
        try:
            row = briefing.make(db, current_user, key, today, facts, urls)
            shown = briefing.display(row)
        except briefing.BriefingError as exc:
            error = str(exc)
    preps = {}
    for t in (dash.attention if dash else []):
        cached = briefing.get_today(db, current_user, briefing.prep_scope_key(t.team), today)
        preps[t.team.id] = briefing.display(cached) if cached else None
    return {
        "briefing_on": True,
        "preps": preps,
        "briefing": shown,
        "briefing_error": error,
        "briefing_tz": tz_of(current_user.organization.timezone),
    }


@router.get("/")
def dashboard(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    # The current team's numbers - or, under an admin's "All teams", the whole org's.
    team_ids = team_ctx.scope_ids

    open_rocks = db.scalar(
        select(func.count())
        .select_from(Rock)
        .where(Rock.team_id.in_(team_ids), Rock.status != RockStatus.DONE)
    )
    off_track_rocks = db.scalar(
        select(func.count())
        .select_from(Rock)
        .where(Rock.team_id.in_(team_ids), Rock.status == RockStatus.OFF_TRACK)
    )
    open_issues = db.scalar(
        select(func.count())
        .select_from(Issue)
        .where(Issue.team_id.in_(team_ids), Issue.status == IssueStatus.OPEN)
    )
    upcoming_meetings = db.scalars(
        select(Meeting)
        .options(joinedload(Meeting.team))
        .where(
            Meeting.team_id.in_(team_ids),
            Meeting.status == MeetingStatus.SCHEDULED,
            Meeting.scheduled_start >= datetime.now(timezone.utc),
        )
        .order_by(Meeting.scheduled_start)
        .limit(5)
    ).all()

    _, _, _, dash = _view(db, current_user, team_ctx)

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "current_user": current_user,
            "dash": dash,
            **_briefing_context(request, db, current_user, team_ctx),
            "open_rocks": open_rocks,
            "off_track_rocks": off_track_rocks,
            "open_issues": open_issues,
            "upcoming_meetings": upcoming_meetings,
        },
    )


@router.post("/dashboard/briefing")
def make_briefing(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Write (or rewrite) today's briefing for what the Dashboard is showing; returns the card."""
    return templates.TemplateResponse(
        request,
        "_briefing.html",
        {"current_user": current_user,
         **_briefing_context(request, db, current_user, team_ctx, ask=True)},
    )


@router.post("/dashboard/prep/{team_id}")
def make_prep(
    team_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Write (or rewrite) today's meeting-prep brief for a team the user administers."""
    team_ctx.require_admin(team_id)
    team = team_ctx.get_team(team_id)
    context = {"current_user": current_user, "prep_team": team, "briefing_on": settings.chat_configured,
               "briefing_tz": tz_of(current_user.organization.timezone), "prep_error": None}
    if settings.chat_configured:
        today = datetime.now(context["briefing_tz"]).date()
        key = briefing.prep_scope_key(team)
        row = briefing.get_today(db, current_user, key, today)
        if row is None or briefing.display(row).can_refresh:
            facts, urls = briefing.build_prep_facts(db, team, today, context["briefing_tz"])
            try:
                row = briefing.make(db, current_user, key, today, facts, urls, system=briefing.PREP_PROMPT, kind="prep")
            except briefing.BriefingError as exc:
                context["prep_error"] = str(exc)
        context["prep"] = briefing.display(row) if row else None
    return templates.TemplateResponse(request, "_prep.html", context)
