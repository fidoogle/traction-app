from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_db
from app.core.dashboard import build_dashboard
from app.core.org_time import tz_of
from app.models import Issue, IssueStatus, Meeting, MeetingStatus, Rock, RockStatus
from app.models.user import User
from app.web.deps import get_current_user_web, get_team_context
from app.web.team_context import TeamContext
from app.web.templates import templates

router = APIRouter()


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

    scope_teams = [t for t in team_ctx.teams if t.id in set(team_ids)]
    today = datetime.now(tz_of(current_user.organization.timezone)).date()
    dash = build_dashboard(
        db, current_user, scope_teams, team_ctx.admin_team_ids, team_ctx.current is None, today
    )

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "current_user": current_user,
            "dash": dash,
            "open_rocks": open_rocks,
            "off_track_rocks": off_track_rocks,
            "open_issues": open_issues,
            "upcoming_meetings": upcoming_meetings,
        },
    )
