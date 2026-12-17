"""Global add drawer (topbar +): log an Issue, To-Do or Rock from any page."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.models import Issue, User, UserRole
from app.web.deps import get_current_user_web, get_team_context
from app.web.rocks_routes import _current_quarter
from app.web.team_context import TeamContext, team_people
from app.web.templates import templates

router = APIRouter(prefix="/quick-add")


@router.get("")
def quick_add_form(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    if current_user.role == UserRole.VIEWER:
        raise HTTPException(status_code=403)
    default_team = team_ctx.default_team(current_user.team_id)
    # Rocks can only be added on teams the user administers.
    rock_teams = team_ctx.admin_teams
    rock_default = default_team if default_team in rock_teams else None
    if rock_default is None and rock_teams:
        rock_default = rock_teams[0]
    return templates.TemplateResponse(
        request,
        "_quick_add.html",
        {
            "current_user": current_user,
            "teams": team_ctx.teams,
            "default_team_id": default_team.id if default_team else None,
            "rock_teams": rock_teams,
            "rock_default_team_id": rock_default.id if rock_default else None,
            "default_quarter": _current_quarter(),
            "people": team_people(db, team_ctx),
            "org_issues": db.scalars(
                select(Issue)
                .where(Issue.team_id.in_(team_ctx.team_ids))
                .order_by(Issue.title)
            ).all(),
        },
    )
