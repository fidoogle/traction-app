"""What a list page does with ?team= and ?focus= (see app/core/links.py).

  ?team=all | <team id>   show all of your teams, or just that one, for this
                          request only. The "current team" choice is untouched.
                          Anything you can't reach is ignored.
  ?focus=<item id>        the item is on one of your teams: make that team current
                          (as opening another team's scorecard does) so the item
                          is on the page; static/focus.js then scrolls to it and
                          highlights it. Unknown or unreachable ids are ignored,
                          so a link never reveals whether an item exists.

Each list adds its own filters (status, owner, ...) on top.
"""

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Type, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.responses import Response

from app.models.base import Base
from app.web.team_context import TeamContext, remember_team

E = TypeVar("E", bound=Enum)


def parse_uuid(value: Optional[str]) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def parse_enum(enum_class: Type[E], value: Optional[str]) -> Optional[E]:
    """The enum member for a query value, or None if it isn't one."""
    try:
        return enum_class(value) if value else None
    except ValueError:
        return None


@dataclass
class ListScope:
    """Which teams a list shows, and what the page should say about it."""

    team_ids: list[uuid.UUID]
    # Shown in the "Filtered" banner. Starts with the team choice, if any;
    # the list adds its own filters.
    filters: list[str] = field(default_factory=list)
    # Set when ?focus= moved the user to another of their teams.
    switched_team: Optional[uuid.UUID] = None

    def finish(self, response: Response) -> Response:
        """Remember a team switch caused by ?focus= on the browser."""
        if self.switched_team is not None:
            remember_team(response, str(self.switched_team))
        return response


def resolve_scope(
    db: Session,
    team_ctx: TeamContext,
    model: Optional[Type[Base]],
    team: Optional[str],
    focus: Optional[str],
) -> ListScope:
    """Apply ?team= and ?focus= to a list. `model` is what the list shows (it
    needs a team_id column), or None for a page with no ?focus=."""
    scope = ListScope(team_ids=team_ctx.scope_ids)
    explicit_team = False

    if team == "all":
        scope.team_ids, explicit_team = team_ctx.team_ids, True
        scope.filters.append("All of your teams")
    else:
        team_id = parse_uuid(team)
        picked = next((t for t in team_ctx.teams if t.id == team_id), None) if team_id else None
        if picked is not None:
            scope.team_ids, explicit_team = [picked.id], True
            scope.filters.append(f"Team: {picked.name}")

    focus_id = parse_uuid(focus)
    if focus_id is not None and model is not None and not explicit_team:
        item_team = db.scalar(
            select(model.team_id).where(model.id == focus_id, model.team_id.in_(team_ctx.team_ids))
        )
        if item_team is not None and item_team not in scope.team_ids and team_ctx.follow(item_team):
            scope.switched_team = item_team
            scope.team_ids = team_ctx.scope_ids
    return scope


def follow_team_param(team_ctx: TeamContext, team: Optional[str]) -> Optional[uuid.UUID]:
    """For a page that is about one team (the VTO, the accountability chart):
    switch to ?team= if it's one of yours. Returns the team to remember, if it
    changed. Unlike a list, an admin on "All teams" is switched too, since a
    single team's page has nothing to show for "all"."""
    team_id = parse_uuid(team)
    picked = next((t for t in team_ctx.teams if t.id == team_id), None) if team_id else None
    if picked is None or (team_ctx.current is not None and team_ctx.current.id == picked.id):
        return None
    team_ctx.current = picked
    return picked.id
