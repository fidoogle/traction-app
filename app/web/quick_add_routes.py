"""Global add drawer (topbar +): add an Issue, To-Do, Rock, Scorecard, Measurable, User or Team from any page."""

import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_db
from app.core.measurable_templates import PREFIX, starter_options, team_key
from app.models import GoalDirection, Issue, MeasurableUnit, Scorecard, Team, User, UserRole
from app.web.deps import get_current_user_web, get_team_context
from app.web.rocks_routes import _current_quarter
from app.web.team_context import TeamContext, team_people
from app.web.templates import templates

router = APIRouter(prefix="/quick-add")


@router.get("")
def quick_add_form(
    request: Request,
    scorecard: Optional[uuid.UUID] = None,  # the scorecard on screen, if any
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    if current_user.role == UserRole.VIEWER:
        raise HTTPException(status_code=403)
    default_team = team_ctx.default_team(current_user.team_id)
    # Rocks, scorecards and measurables can only be added on teams the user administers.
    admin_teams = team_ctx.admin_teams
    admin_default = default_team if default_team in admin_teams else None
    if admin_default is None and admin_teams:
        admin_default = admin_teams[0]

    def scorecards(team_ids):
        return db.scalars(
            select(Scorecard)
            .where(Scorecard.team_id.in_(team_ids))
            .options(selectinload(Scorecard.team))
            .order_by(Scorecard.start_date.desc(), Scorecard.name)
        ).all()

    admin_scorecards = scorecards([t.id for t in admin_teams])
    default_scorecard = next((s for s in admin_scorecards if s.id == scorecard), None)
    if default_scorecard is None and admin_default is not None:
        default_scorecard = next(
            (s for s in admin_scorecards if s.team_id == admin_default.id), None
        )
    # Adding users: an org admin to any team, a team admin to their own.
    is_org_admin = current_user.role == UserRole.ADMIN
    if is_org_admin:
        user_teams = db.scalars(
            select(Team).where(Team.org_id == current_user.org_id).order_by(Team.name)
        ).all()
    else:
        user_teams = admin_teams[:1]
    return templates.TemplateResponse(
        request,
        "_quick_add.html",
        {
            "current_user": current_user,
            "teams": team_ctx.teams,
            "default_team_id": default_team.id if default_team else None,
            "admin_teams": admin_teams,
            "user_teams": user_teams,
            "is_org_admin": is_org_admin,
            "UserRole": UserRole,
            "admin_default_team_id": admin_default.id if admin_default else None,
            "default_quarter": _current_quarter(),
            "default_start": date.today(),
            "copy_sources": scorecards(team_ctx.team_ids),
            "starter_templates": starter_options(),
            "team_key": team_key,
            "template_prefix": PREFIX,
            "admin_scorecards": admin_scorecards,
            "default_scorecard_id": default_scorecard.id if default_scorecard else None,
            "units": list(MeasurableUnit),
            "directions": list(GoalDirection),
            "people": team_people(db, team_ctx),
            "org_issues": db.scalars(
                select(Issue)
                .where(Issue.team_id.in_(team_ctx.team_ids))
                .order_by(Issue.title)
            ).all(),
        },
    )
