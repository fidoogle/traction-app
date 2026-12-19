"""The chat assistant's tools. Every one is read-only and works inside the asking
user's own teams (ChatContext.team_ids); see PLAN-CHAT.md.

Deliberately absent: People Analyzer entries and anything written about a person's
performance. No tool here reads them, and the activity feed and keyword search skip
them too.

Conventions
  - `team` accepts a team's name or id, or "all" (the default): all the user's teams.
  - People are named by name ("Maria"), or "me". Ambiguous names come back as an error
    listing the candidates, so the model can ask.
  - Lists carry total / returned / truncated, and every record carries a `url` the
    model can show the user (built by app/core/links.py).
"""

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.chat.context import ChatContext
from app.chat.registry import DEFAULT_LIMIT, MAX_LIMIT, Param, ToolError, tool
from app.config import settings
from app.core import links, meeting_session
from app.core.activity import ENTITY_TYPES
from app.core.org_time import format_short, local_to_utc, to_local
from app.core.scorecard_format import format_goal, format_value, goal_met
from app.models import (
    ActivityLog,
    Issue,
    IssueStatus,
    Measurable,
    Meeting,
    MeetingStatus,
    Rock,
    RockMilestone,
    RockStatus,
    Scorecard,
    Seat,
    Team,
    TeamMembership,
    Todo,
    TodoStatus,
    User,
)
from app.models.enums import status_order
from app.models.scorecard import SCORECARD_WEEKS
from app.models.vto import VTO

NOTES_MAX = 2000
SEARCH_PER_TYPE = 10
# Activity about these is never shown to chat (People Analyzer is excluded entirely;
# user and organization changes have no team, so team scoping drops them anyway).
ACTIVITY_EXCLUDED = ("people_analyzer_entry", "user", "organization")

TEAM_PARAM = Param(
    "string",
    "A team's name or id. Leave out (or 'all') for all of the user's teams.",
)
PERSON_PARAM = "A person's name (first name is fine) or 'me'."
LIMIT_PARAM = Param(
    "integer", f"Most rows to return (default {DEFAULT_LIMIT}, max {MAX_LIMIT}).",
    minimum=1, maximum=MAX_LIMIT,
)


# --- Shared helpers -----------------------------------------------------------


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ToolError(f"{what} must be an id from an earlier tool result.") from None


def _date(value: str, what: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"{what} must be a date like 2026-10-31.") from None


def _limit(limit: Optional[int]) -> int:
    return limit or DEFAULT_LIMIT


def _like(text: str) -> str:
    """A LIKE pattern matching `text` anywhere, with its wildcards made plain."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _notes(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    return text if len(text) <= NOTES_MAX else text[:NOTES_MAX] + " ...(cut off)"


def _page(total: int, items: list[dict], extra: Optional[dict] = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "total": total,
        "returned": len(items),
        "truncated": total > len(items),
        "items": items,
    }
    if extra:
        out.update(extra)
    return out


def _teams(ctx: ChatContext, team: Optional[str]) -> list[Team]:
    """The teams a `team` argument means, always inside the user's own."""
    if not team or team.casefold() in ("all", "any", "every team", "all teams"):
        return ctx.teams
    try:
        wanted = uuid.UUID(team)
    except ValueError:
        wanted = None
    if wanted is not None:
        match = [t for t in ctx.teams if t.id == wanted]
    else:
        exact = [t for t in ctx.teams if t.name.casefold() == team.casefold()]
        match = exact or [t for t in ctx.teams if team.casefold() in t.name.casefold()]
    if len(match) == 1:
        return match
    names = ", ".join(t.name for t in ctx.teams) or "none"
    if not match:
        raise ToolError(f"No team matches '{team}'. The user's teams: {names}.")
    raise ToolError(f"'{team}' matches several teams ({', '.join(t.name for t in match)}). Be specific.")


def _person(ctx: ChatContext, who: str) -> User:
    if who.casefold() in ("me", "myself", "i", "mine"):
        return ctx.user
    people = ctx.people()
    try:
        wanted = uuid.UUID(who)
    except ValueError:
        wanted = None
    if wanted is not None:
        match = [p for p in people if p.id == wanted]
    else:
        key = who.casefold()
        exact = [p for p in people if p.name.casefold() == key]
        first = [p for p in people if p.name.casefold().split(" ")[0] == key]
        match = exact or first or [p for p in people if key in p.name.casefold()]
    if len(match) == 1:
        return match[0]
    if not match:
        raise ToolError(f"No person matches '{who}' on the user's teams.")
    raise ToolError(
        f"'{who}' matches several people: {', '.join(p.name for p in match)}. Ask which one."
    )


def _team_names(user: User) -> list[str]:
    return sorted(m.team.name for m in user.memberships)


def _day(moment: Optional[datetime], ctx: ChatContext) -> Optional[str]:
    return to_local(moment, ctx.tz).date().isoformat() if moment else None


# Scorecard weeks ---------------------------------------------------------------


def _current_week(card: Scorecard, today: date) -> int:
    """0 before it starts, 1-13 while it runs, 13 once it has ended."""
    if today < card.start_date:
        return 0
    return min(SCORECARD_WEEKS, (today - card.start_date).days // 7 + 1)


def _card_state(card: Scorecard, today: date) -> str:
    if today < card.start_date:
        return "upcoming"
    return "past" if today > card.end_date else "current"


def _week_label(card: Scorecard, week: int) -> str:
    start = card.week_start(week)
    return f"{start.strftime('%b')} {start.day}"


def _entries(measurable: Measurable) -> dict[int, float]:
    return {e.week_number: e.actual_value for e in measurable.scorecard_entries}


def _miss_streak(measurable: Measurable, week: int) -> int:
    """Weeks in a row below goal, ending at `week` (0 if that week hit or is blank)."""
    values = _entries(measurable)
    streak = 0
    for n in range(week, 0, -1):
        if n in values and not goal_met(values[n], measurable.goal_value, measurable.goal_direction):
            streak += 1
        else:
            break
    return streak


def _cards(ctx: ChatContext, teams: list[Team]) -> list[Scorecard]:
    return list(
        ctx.db.scalars(
            select(Scorecard)
            .where(Scorecard.team_id.in_([t.id for t in teams]))
            .options(
                joinedload(Scorecard.team),
                selectinload(Scorecard.measurables).joinedload(Measurable.owner),
                selectinload(Scorecard.measurables).selectinload(Measurable.scorecard_entries),
            )
            .order_by(Scorecard.start_date.desc(), Scorecard.name)
        ).unique()
    )


def _card_by_id(ctx: ChatContext, scorecard_id: uuid.UUID) -> Scorecard:
    card = ctx.db.scalar(
        select(Scorecard)
        .where(Scorecard.id == scorecard_id, Scorecard.team_id.in_(ctx.team_ids))
        .options(
            joinedload(Scorecard.team),
            selectinload(Scorecard.measurables).joinedload(Measurable.owner),
            selectinload(Scorecard.measurables).selectinload(Measurable.scorecard_entries),
        )
    )
    if card is None:
        raise ToolError("No such scorecard on the user's teams.")
    return card


# --- Context and people -------------------------------------------------------


@tool(
    "get_my_context",
    """Who is asking and what today is: the user's name, role, teams, the organization's
    time zone, today's date and the current quarter. Call this first when a question
    depends on 'me', 'my team', 'this quarter' or 'today'.""",
)
def get_my_context(ctx: ChatContext) -> dict[str, Any]:
    admin_of = set()
    for membership in ctx.user.memberships:
        if membership.is_team_admin:
            admin_of.add(membership.team_id)
    return {
        "user": {"name": ctx.user.name, "role": ctx.user.role.value},
        "organization": ctx.user.organization.name,
        "time_zone": str(ctx.tz),
        "today": ctx.today.isoformat(),
        "weekday": ctx.today.strftime("%A"),
        "current_quarter": ctx.quarter,
        "teams": [
            {
                "name": t.name,
                "id": t.id,
                "meeting_day": t.meeting_day,
                "you_administer": ctx.is_admin or t.id in admin_of,
            }
            for t in ctx.teams
        ],
    }


@tool("list_teams", "List the teams the user can see, with each team's member count.")
def list_teams(ctx: ChatContext) -> dict[str, Any]:
    counts = dict(
        ctx.db.execute(
            select(TeamMembership.team_id, func.count())
            .where(TeamMembership.team_id.in_(ctx.team_ids))
            .group_by(TeamMembership.team_id)
        ).all()
    )
    items = [
        {"id": t.id, "name": t.name, "meeting_day": t.meeting_day, "members": counts.get(t.id, 0)}
        for t in ctx.teams
    ]
    return _page(len(items), items)


@tool(
    "list_people",
    """List people on the user's teams: name, teams and seat titles. Filter by team or by
    part of a name.""",
    team=TEAM_PARAM,
    name_contains=Param("string", "Part of a person's name."),
    limit=LIMIT_PARAM,
)
def list_people(
    ctx: ChatContext, team: Optional[str] = None, name_contains: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    teams = _teams(ctx, team)
    ids = {t.id for t in teams}
    users = [
        p for p in ctx.people()
        if (not name_contains or name_contains.casefold() in p.name.casefold())
        and (team is None or any(m.team_id in ids for m in p.memberships))
    ]
    seats: dict[uuid.UUID, list[str]] = {}
    for seat in ctx.db.scalars(
        select(Seat).where(Seat.team_id.in_(ctx.team_ids), Seat.user_id.is_not(None))
    ):
        seats.setdefault(seat.user_id, []).append(seat.title)
    items = []
    for person in users[: _limit(limit)]:
        item: dict[str, Any] = {
            "name": person.name,
            "teams": [n for n in _team_names(person)],
            "seats": sorted(seats.get(person.id, [])),
        }
        if ctx.is_admin:  # as on the Users page, admins only
            item["role"] = person.role.value
            item["email"] = person.email
        items.append(item)
    return _page(len(users), items)


# --- Rocks ----------------------------------------------------------------------


def _rock_item(rock: Rock, ctx: ChatContext) -> dict[str, Any]:
    open_dates = [m.due_date for m in rock.milestones if not m.is_done and m.due_date]
    return {
        "id": rock.id,
        "title": rock.title,
        "status": rock.status.value,
        "quarter": rock.quarter,
        "owner": rock.owner.name,
        "team": rock.team.name,
        "milestones_done": rock.milestones_done,
        "milestones_total": len(rock.milestones),
        "milestones_overdue": rock.milestones_overdue(ctx.today),
        "next_milestone_due": min(open_dates) if open_dates else None,
        "url": links.entity_url("rock", rock.id),
    }


@tool(
    "search_rocks",
    """Find Rocks (quarterly priorities). All filters optional and combined. Use it for
    'which rocks are off track', 'what is Maria's rock this quarter', 'rocks due soon'.""",
    team=TEAM_PARAM,
    owner=Param("string", PERSON_PARAM),
    status=Param("string", "Rock status.", enum=tuple(s.value for s in RockStatus)),
    quarter=Param("string", "Quarter like 2026-Q4."),
    text=Param("string", "Words to find in the title or notes."),
    milestone_due_before=Param(
        "string", "YYYY-MM-DD: only rocks with an unfinished milestone due on or before this day."
    ),
    limit=LIMIT_PARAM,
)
def search_rocks(
    ctx: ChatContext, team=None, owner=None, status=None, quarter=None, text=None,
    milestone_due_before=None, limit=None,
) -> dict[str, Any]:
    conds = [Rock.team_id.in_([t.id for t in _teams(ctx, team)])]
    if owner:
        conds.append(Rock.owner_id == _person(ctx, owner).id)
    if status:
        conds.append(Rock.status == RockStatus(status))
    if quarter:
        conds.append(Rock.quarter == quarter)
    if text:
        conds.append(or_(Rock.title.ilike(_like(text), escape="\\"),
                         Rock.notes.ilike(_like(text), escape="\\")))
    if milestone_due_before:
        cutoff = _date(milestone_due_before, "milestone_due_before")
        conds.append(
            select(RockMilestone.id)
            .where(
                RockMilestone.rock_id == Rock.id,
                RockMilestone.completed_at.is_(None),
                RockMilestone.due_date <= cutoff,
            )
            .exists()
        )
    total = ctx.db.scalar(select(func.count()).select_from(Rock).where(*conds))
    rocks = ctx.db.scalars(
        select(Rock).where(*conds)
        .options(joinedload(Rock.owner), joinedload(Rock.team), selectinload(Rock.milestones))
        .order_by(status_order(Rock.status), Rock.quarter.desc(), Rock.title)
        .limit(_limit(limit))
    ).unique().all()
    return _page(total, [_rock_item(r, ctx) for r in rocks])


@tool(
    "get_rock",
    "One Rock in full: its milestones (done or not, due dates, notes) and its notes.",
    rock_id=Param("string", "The rock's id, from search_rocks.", required=True),
)
def get_rock(ctx: ChatContext, rock_id: str) -> dict[str, Any]:
    rock = ctx.db.scalar(
        select(Rock)
        .where(Rock.id == _uuid(rock_id, "rock_id"), Rock.team_id.in_(ctx.team_ids))
        .options(joinedload(Rock.owner), joinedload(Rock.team), selectinload(Rock.milestones))
    )
    if rock is None:
        raise ToolError("No such rock on the user's teams.")
    return {
        **_rock_item(rock, ctx),
        "notes": _notes(rock.notes),
        "milestones": [
            {
                "title": m.title,
                "due_date": m.due_date,
                "done": m.is_done,
                "completed_on": _day(m.completed_at, ctx),
                "overdue": m.is_overdue(ctx.today),
                "notes": _notes(m.notes),
            }
            for m in rock.milestones
        ],
    }


# --- Scorecards -----------------------------------------------------------------


@tool(
    "list_scorecards",
    "List 13-week scorecards (current, upcoming, past) with their teams and measurable counts.",
    team=TEAM_PARAM,
    limit=LIMIT_PARAM,
)
def list_scorecards(ctx: ChatContext, team=None, limit=None) -> dict[str, Any]:
    cards = _cards(ctx, _teams(ctx, team))
    items = [
        {
            "id": c.id,
            "name": c.name,
            "team": c.team.name,
            "state": _card_state(c, ctx.today),
            "start_date": c.start_date,
            "end_date": c.end_date,
            "current_week": _current_week(c, ctx.today),
            "measurables": len(c.measurables),
            "url": links.scorecard_url(c.id),
        }
        for c in cards
    ]
    return _page(len(items), items[: _limit(limit)])


@tool(
    "get_scorecard",
    """A scorecard's measurables with their weekly results, each marked as meeting its
    goal or not, plus the weeks with nothing entered. Give scorecard_id, or a team to get
    that team's current scorecard.""",
    scorecard_id=Param("string", "From list_scorecards."),
    team=Param("string", "A team name or id: use its current scorecard."),
    weeks=Param(
        "integer", "How many of the most recent weeks to show (default 6).",
        minimum=1, maximum=SCORECARD_WEEKS,
    ),
)
def get_scorecard(ctx: ChatContext, scorecard_id=None, team=None, weeks=None) -> dict[str, Any]:
    if scorecard_id:
        card = _card_by_id(ctx, _uuid(scorecard_id, "scorecard_id"))
    else:
        if not team:
            raise ToolError("Give scorecard_id or team.")
        cards = _cards(ctx, _teams(ctx, team))
        current = [c for c in cards if _card_state(c, ctx.today) == "current"]
        picked = current or [c for c in cards if _card_state(c, ctx.today) == "past"] or cards
        if not picked:
            raise ToolError("That team has no scorecard.")
        card = picked[0]
    now = _current_week(card, ctx.today)
    first = max(1, now - (weeks or 6) + 1)
    shown = list(range(first, now + 1)) if now else []
    out = []
    for m in card.measurables:
        values = _entries(m)
        out.append(
            {
                "id": m.id,
                "name": m.name,
                "owner": m.owner.name if m.owner else None,
                "goal": format_goal(m.goal_value, m.unit, m.goal_direction),
                "results": [
                    {
                        "week": n,
                        "week_of": _week_label(card, n),
                        "value": format_value(values[n], m.unit),
                        "met_goal": goal_met(values[n], m.goal_value, m.goal_direction),
                    }
                    for n in shown if n in values
                ],
                # The running week isn't "missing" yet; only weeks that are over.
                "not_entered_weeks": [n for n in shown if n not in values and n < now],
                "weeks_in_a_row_below_goal": _miss_streak(m, now),
                "url": links.scorecard_url(card.id, m.id, now or None),
            }
        )
    return {
        "scorecard": {
            "id": card.id,
            "name": card.name,
            "team": card.team.name,
            "state": _card_state(card, ctx.today),
            "start_date": card.start_date,
            "end_date": card.end_date,
            "current_week": now,
            "weeks_shown": shown,
            "url": links.scorecard_url(card.id),
        },
        "measurables": out,
    }


@tool(
    "get_measurable_trend",
    """How one measurable has done week by week: every result with whether it met the goal,
    the hit rate, the average and the current run of misses.""",
    measurable_id=Param("string", "From get_scorecard.", required=True),
)
def get_measurable_trend(ctx: ChatContext, measurable_id: str) -> dict[str, Any]:
    m = ctx.db.scalar(
        select(Measurable)
        .join(Scorecard, Measurable.scorecard_id == Scorecard.id)
        .where(Measurable.id == _uuid(measurable_id, "measurable_id"),
               Scorecard.team_id.in_(ctx.team_ids))
        .options(
            joinedload(Measurable.owner),
            joinedload(Measurable.scorecard).joinedload(Scorecard.team),
            selectinload(Measurable.scorecard_entries),
        )
    )
    if m is None:
        raise ToolError("No such measurable on the user's teams.")
    card = m.scorecard
    values = _entries(m)
    weeks = sorted(values)
    met = {n: goal_met(values[n], m.goal_value, m.goal_direction) for n in weeks}
    now = _current_week(card, ctx.today)
    return {
        "measurable": m.name,
        "owner": m.owner.name if m.owner else None,
        "team": card.team.name,
        "scorecard": card.name,
        "goal": format_goal(m.goal_value, m.unit, m.goal_direction),
        "results": [
            {"week": n, "week_of": _week_label(card, n), "value": format_value(values[n], m.unit),
             "met_goal": met[n]}
            for n in weeks
        ],
        "weeks_entered": len(weeks),
        "weeks_met_goal": sum(met.values()),
        "hit_rate_percent": round(100 * sum(met.values()) / len(weeks)) if weeks else None,
        "average": format_value(sum(values.values()) / len(weeks), m.unit) if weeks else None,
        "weeks_in_a_row_below_goal": _miss_streak(m, now),
        "url": links.scorecard_url(card.id, m.id, now or None),
    }


@tool(
    "find_missed_measurables",
    """On current scorecards, which measurables missed their goal in a given week, and which
    have nothing entered. Defaults to the running week; pass the previous week number to
    check the week that just finished.""",
    team=TEAM_PARAM,
    week=Param("integer", "Scorecard week 1-13 (default: the running week).",
               minimum=1, maximum=SCORECARD_WEEKS),
)
def find_missed_measurables(ctx: ChatContext, team=None, week=None) -> dict[str, Any]:
    missed, not_entered, scorecards = [], [], []
    for card in _cards(ctx, _teams(ctx, team)):
        if _card_state(card, ctx.today) != "current":
            continue
        wk = week or _current_week(card, ctx.today)
        scorecards.append({"name": card.name, "team": card.team.name, "week": wk,
                           "week_of": _week_label(card, wk)})
        for m in card.measurables:
            values = _entries(m)
            base = {
                "measurable": m.name, "owner": m.owner.name if m.owner else None,
                "team": card.team.name, "scorecard": card.name, "week": wk,
                "goal": format_goal(m.goal_value, m.unit, m.goal_direction),
                "url": links.scorecard_url(card.id, m.id, wk),
            }
            if wk not in values:
                not_entered.append(base)
            elif not goal_met(values[wk], m.goal_value, m.goal_direction):
                missed.append({**base, "value": format_value(values[wk], m.unit),
                               "weeks_in_a_row_below_goal": _miss_streak(m, wk)})
    return {"scorecards_checked": scorecards, "missed_goal": missed, "not_entered": not_entered}


# --- Issues ---------------------------------------------------------------------


def _issue_item(issue: Issue, ctx: ChatContext) -> dict[str, Any]:
    return {
        "id": issue.id, "title": issue.title, "status": issue.status.value,
        "priority": issue.priority, "team": issue.team.name,
        "created": _day(issue.created_at, ctx), "has_notes": bool(issue.notes),
        "url": links.entity_url("issue", issue.id),
    }


@tool(
    "search_issues",
    "Find Issues (the issues list). All filters optional and combined.",
    team=TEAM_PARAM,
    status=Param("string", "Issue status.", enum=tuple(s.value for s in IssueStatus)),
    text=Param("string", "Words to find in the title or notes."),
    created_since=Param("string", "YYYY-MM-DD: only issues added on or after this day."),
    limit=LIMIT_PARAM,
)
def search_issues(
    ctx: ChatContext, team=None, status=None, text=None, created_since=None, limit=None,
) -> dict[str, Any]:
    conds = [Issue.team_id.in_([t.id for t in _teams(ctx, team)])]
    if status:
        conds.append(Issue.status == IssueStatus(status))
    if text:
        conds.append(or_(Issue.title.ilike(_like(text), escape="\\"),
                         Issue.notes.ilike(_like(text), escape="\\")))
    if created_since:
        conds.append(Issue.created_at >= local_to_utc(_date(created_since, "created_since"),
                                                       time.min, ctx.tz))
    total = ctx.db.scalar(select(func.count()).select_from(Issue).where(*conds))
    issues = ctx.db.scalars(
        select(Issue).where(*conds).options(joinedload(Issue.team))
        .order_by(status_order(Issue.status), Issue.priority, Issue.title)
        .limit(_limit(limit))
    ).unique().all()
    return _page(total, [_issue_item(i, ctx) for i in issues])


@tool(
    "get_issue",
    "One Issue in full: notes and the to-dos linked to it.",
    issue_id=Param("string", "From search_issues.", required=True),
)
def get_issue(ctx: ChatContext, issue_id: str) -> dict[str, Any]:
    issue = ctx.db.scalar(
        select(Issue)
        .where(Issue.id == _uuid(issue_id, "issue_id"), Issue.team_id.in_(ctx.team_ids))
        .options(joinedload(Issue.team), selectinload(Issue.todos).joinedload(Todo.owner))
    )
    if issue is None:
        raise ToolError("No such issue on the user's teams.")
    return {
        **_issue_item(issue, ctx),
        "notes": _notes(issue.notes),
        "todos": [
            {"id": t.id, "title": t.title, "status": t.status.value, "owner": t.owner.name,
             "due_date": t.due_date, "url": links.entity_url("todo", t.id)}
            for t in issue.todos
        ],
    }


# --- To-dos ---------------------------------------------------------------------


def _todo_item(todo: Todo, ctx: ChatContext) -> dict[str, Any]:
    return {
        "id": todo.id, "title": todo.title, "status": todo.status.value,
        "owner": todo.owner.name, "team": todo.team.name, "due_date": todo.due_date,
        "overdue": bool(todo.status == TodoStatus.OPEN and todo.due_date
                        and todo.due_date < ctx.today),
        "issue": todo.issue.title if todo.issue else None,
        "url": links.entity_url("todo", todo.id),
    }


@tool(
    "search_todos",
    """Find To-Dos. All filters optional and combined. For 'what is overdue' use overdue=true;
    for 'what is due this week' use due_after and due_before.""",
    team=TEAM_PARAM,
    owner=Param("string", PERSON_PARAM),
    status=Param("string", "To-do status.", enum=tuple(s.value for s in TodoStatus)),
    overdue=Param("boolean", "Only open to-dos whose due date has passed."),
    due_before=Param("string", "YYYY-MM-DD: due on or before this day."),
    due_after=Param("string", "YYYY-MM-DD: due on or after this day."),
    text=Param("string", "Words to find in the title or notes."),
    limit=LIMIT_PARAM,
)
def search_todos(
    ctx: ChatContext, team=None, owner=None, status=None, overdue=None, due_before=None,
    due_after=None, text=None, limit=None,
) -> dict[str, Any]:
    conds = [Todo.team_id.in_([t.id for t in _teams(ctx, team)])]
    if owner:
        conds.append(Todo.owner_id == _person(ctx, owner).id)
    if status:
        conds.append(Todo.status == TodoStatus(status))
    if overdue:
        conds += [Todo.status == TodoStatus.OPEN, Todo.due_date < ctx.today]
    if due_before:
        conds.append(Todo.due_date <= _date(due_before, "due_before"))
    if due_after:
        conds.append(Todo.due_date >= _date(due_after, "due_after"))
    if text:
        conds.append(or_(Todo.title.ilike(_like(text), escape="\\"),
                         Todo.notes.ilike(_like(text), escape="\\")))
    total = ctx.db.scalar(select(func.count()).select_from(Todo).where(*conds))
    todos = ctx.db.scalars(
        select(Todo).where(*conds)
        .options(joinedload(Todo.owner), joinedload(Todo.issue), joinedload(Todo.team))
        .order_by(status_order(Todo.status), Todo.due_date.is_(None), Todo.due_date, Todo.title)
        .limit(_limit(limit))
    ).unique().all()
    return _page(total, [_todo_item(t, ctx) for t in todos])


@tool(
    "get_todo",
    "One To-Do in full, with its notes.",
    todo_id=Param("string", "From search_todos.", required=True),
)
def get_todo(ctx: ChatContext, todo_id: str) -> dict[str, Any]:
    todo = ctx.db.scalar(
        select(Todo)
        .where(Todo.id == _uuid(todo_id, "todo_id"), Todo.team_id.in_(ctx.team_ids))
        .options(joinedload(Todo.owner), joinedload(Todo.issue), joinedload(Todo.team))
    )
    if todo is None:
        raise ToolError("No such to-do on the user's teams.")
    return {**_todo_item(todo, ctx), "created": _day(todo.created_at, ctx),
            "notes": _notes(todo.notes)}


# --- Meetings -------------------------------------------------------------------


def _meeting_item(m: Meeting, ctx: ChatContext) -> dict[str, Any]:
    return {
        "id": m.id, "team": m.team.name, "status": m.status.value,
        "starts": format_short(m.scheduled_start, ctx.tz),
        "date": to_local(m.scheduled_start, ctx.tz).date().isoformat(),
        "duration_minutes": m.duration_minutes, "location": m.location,
        "url": links.entity_url("meeting", m.id),
    }


@tool(
    "list_meetings",
    """List meetings, newest first. For upcoming ones use status=scheduled with from set to
    today. Dates are days in the organization's time zone.""",
    team=TEAM_PARAM,
    status=Param("string", "Meeting status.", enum=tuple(s.value for s in MeetingStatus)),
    date_from=Param("string", "YYYY-MM-DD, first day to include."),
    date_to=Param("string", "YYYY-MM-DD, last day to include."),
    limit=LIMIT_PARAM,
)
def list_meetings(
    ctx: ChatContext, team=None, status=None, date_from=None, date_to=None, limit=None,
) -> dict[str, Any]:
    conds = [Meeting.team_id.in_([t.id for t in _teams(ctx, team)])]
    if status:
        conds.append(Meeting.status == MeetingStatus(status))
    if date_from:
        conds.append(Meeting.scheduled_start >= local_to_utc(_date(date_from, "date_from"),
                                                              time.min, ctx.tz))
    if date_to:
        conds.append(Meeting.scheduled_start < local_to_utc(
            _date(date_to, "date_to") + timedelta(days=1), time.min, ctx.tz))
    total = ctx.db.scalar(select(func.count()).select_from(Meeting).where(*conds))
    meetings = ctx.db.scalars(
        select(Meeting).where(*conds).options(joinedload(Meeting.team))
        .order_by(Meeting.scheduled_start.desc()).limit(_limit(limit))
    ).unique().all()
    return _page(total, [_meeting_item(m, ctx) for m in meetings])


@tool(
    "get_meeting",
    "One meeting in full, including how long each agenda step took if it was run in the app.",
    meeting_id=Param("string", "From list_meetings.", required=True),
)
def get_meeting(ctx: ChatContext, meeting_id: str) -> dict[str, Any]:
    m = ctx.db.scalar(
        select(Meeting)
        .where(Meeting.id == _uuid(meeting_id, "meeting_id"), Meeting.team_id.in_(ctx.team_ids))
        .options(joinedload(Meeting.team))
    )
    if m is None:
        raise ToolError("No such meeting on the user's teams.")
    out = _meeting_item(m, ctx)
    if m.started_at:
        out["started"] = format_short(m.started_at, ctx.tz)
        out["finished"] = format_short(m.finished_at, ctx.tz) if m.finished_at else None
        seconds = m.step_seconds or []
        out["agenda_minutes_taken"] = [
            {"step": label, "planned": planned, "took": round(seconds[i] / 60, 1)}
            for i, (label, _url, planned) in enumerate(meeting_session.STEPS)
            if i < len(seconds)
        ]
    return out


# --- Accountability chart and VTO -----------------------------------------------


@tool(
    "get_accountability_chart",
    "The accountability chart: each seat, who sits in it (or vacant), who it reports to, and its responsibilities.",
    team=TEAM_PARAM,
)
def get_accountability_chart(ctx: ChatContext, team=None) -> dict[str, Any]:
    seats = ctx.db.scalars(
        select(Seat).where(Seat.team_id.in_([t.id for t in _teams(ctx, team)]))
        .options(joinedload(Seat.team), joinedload(Seat.user), joinedload(Seat.parent))
        .order_by(Seat.title)
    ).unique().all()
    items = [
        {
            "id": s.id, "title": s.title, "team": s.team.name,
            "occupant": s.user.name if s.user else None, "vacant": s.user is None,
            "reports_to": s.parent.title if s.parent else None,
            "responsibilities": list(s.responsibilities or []),
            "url": links.entity_url("seat", s.id),
        }
        for s in seats
    ]
    return _page(len(items), items[:MAX_LIMIT * 2])


@tool(
    "get_vto",
    "A team's Vision/Traction Organizer: core values, core focus, 10-year target, 3-year picture and 1-year plan.",
    team=TEAM_PARAM,
)
def get_vto(ctx: ChatContext, team=None) -> dict[str, Any]:
    teams = _teams(ctx, team)
    by_team = {
        v.team_id: v
        for v in ctx.db.scalars(select(VTO).where(VTO.team_id.in_([t.id for t in teams])))
    }
    items = []
    for t in teams:
        v = by_team.get(t.id)
        item: dict[str, Any] = {"team": t.name, "url": links.list_url("vto", team=t.id)}
        if v is None:
            item["vto"] = None
        else:
            item.update(
                core_values=v.core_values, core_focus_purpose=v.core_focus_purpose,
                core_focus_niche=v.core_focus_niche, ten_year_target=v.ten_year_target,
                three_year_picture=v.three_year_picture, one_year_plan=v.one_year_plan,
            )
        items.append(item)
    return _page(len(items), items)


# --- Overview, history, search --------------------------------------------------


@tool(
    "get_team_summary",
    """Counts for each team (or all): open and off-track rocks, open issues, open and overdue
    to-dos, the next meeting, and how many scorecard measurables are below goal or not
    entered. A good first call for 'how are we doing'. Each count has a link to the filtered page.""",
    team=TEAM_PARAM,
)
def get_team_summary(ctx: ChatContext, team=None) -> dict[str, Any]:
    teams = _teams(ctx, team)
    ids = [t.id for t in teams]

    def grouped(model, status_col, *extra):
        rows = ctx.db.execute(
            select(model.team_id, status_col, func.count()).where(model.team_id.in_(ids), *extra)
            .group_by(model.team_id, status_col)
        ).all()
        out: dict[uuid.UUID, dict[str, int]] = {}
        for team_id, status, n in rows:
            out.setdefault(team_id, {})[status.value] = n
        return out

    rocks = grouped(Rock, Rock.status, Rock.quarter == ctx.quarter)
    issues = grouped(Issue, Issue.status)
    todos = grouped(Todo, Todo.status)
    overdue = dict(
        ctx.db.execute(
            select(Todo.team_id, func.count()).where(
                Todo.team_id.in_(ids), Todo.status == TodoStatus.OPEN, Todo.due_date < ctx.today
            ).group_by(Todo.team_id)
        ).all()
    )
    now = datetime.now(timezone.utc)
    next_meeting = {}
    for m in ctx.db.scalars(
        select(Meeting).where(Meeting.team_id.in_(ids), Meeting.status == MeetingStatus.SCHEDULED,
                              Meeting.scheduled_start >= now).order_by(Meeting.scheduled_start)
    ):
        next_meeting.setdefault(m.team_id, m)
    cards: dict[uuid.UUID, list[Scorecard]] = {}
    for c in _cards(ctx, teams):
        if _card_state(c, ctx.today) == "current":
            cards.setdefault(c.team_id, []).append(c)

    items = []
    for t in teams:
        r, i, d = rocks.get(t.id, {}), issues.get(t.id, {}), todos.get(t.id, {})
        below, blank = 0, 0
        for c in cards.get(t.id, []):
            wk = _current_week(c, ctx.today)
            for m in c.measurables:
                values = _entries(m)
                # Judge the latest finished week, falling back to the running one.
                check = wk - 1 if wk > 1 else wk
                if check not in values:
                    blank += 1
                elif not goal_met(values[check], m.goal_value, m.goal_direction):
                    below += 1
        nm = next_meeting.get(t.id)
        items.append(
            {
                "team": t.name,
                "quarter": ctx.quarter,
                "rocks_this_quarter": {
                    "on_track": r.get("on_track", 0), "off_track": r.get("off_track", 0),
                    "done": r.get("done", 0),
                    "url": links.list_url("rocks", quarter=ctx.quarter, team=t.id),
                    "off_track_url": links.list_url("rocks", status="off_track",
                                                    quarter=ctx.quarter, team=t.id),
                },
                "open_issues": {"count": i.get("open", 0),
                                "url": links.list_url("issues", status="open", team=t.id)},
                "open_todos": {"count": d.get("open", 0),
                               "overdue": overdue.get(t.id, 0),
                               "url": links.list_url("todos", status="open", team=t.id),
                               "overdue_url": links.list_url("todos", overdue=1, team=t.id)},
                "scorecard": {"measurables_below_goal_last_week": below,
                              "measurables_not_entered_last_week": blank,
                              "url": links.list_url("scorecards", team=t.id)},
                "next_meeting": {"starts": format_short(nm.scheduled_start, ctx.tz),
                                 "url": links.entity_url("meeting", nm.id)} if nm else None,
            }
        )
    return _page(len(items), items)


@tool(
    "get_activity",
    """What changed recently on the user's teams: who added, edited or deleted what, newest
    first. Good for 'what happened last week' or 'what did Maria change'.""",
    team=TEAM_PARAM,
    since_days=Param("integer", "How many days back (default 7).", minimum=1, maximum=90),
    entity_type=Param(
        "string", "Only this kind of record.",
        enum=tuple(k for k in ENTITY_TYPES if k not in ACTIVITY_EXCLUDED),
    ),
    actor=Param("string", "Part of the name of the person who made the change."),
    limit=LIMIT_PARAM,
)
def get_activity(
    ctx: ChatContext, team=None, since_days=None, entity_type=None, actor=None, limit=None,
) -> dict[str, Any]:
    days = min(since_days or 7, settings.activity_retention_days)
    conds = [
        ActivityLog.org_id == ctx.user.org_id,
        ActivityLog.team_id.in_([t.id for t in _teams(ctx, team)]),
        ActivityLog.created_at >= datetime.now(timezone.utc) - timedelta(days=days),
        ActivityLog.entity_type.not_in(ACTIVITY_EXCLUDED),
    ]
    if entity_type:
        conds.append(ActivityLog.entity_type == entity_type)
    if actor:
        conds.append(ActivityLog.actor_name.ilike(_like(actor), escape="\\"))
    total = ctx.db.scalar(select(func.count()).select_from(ActivityLog).where(*conds))
    rows = ctx.db.scalars(
        select(ActivityLog).where(*conds).order_by(ActivityLog.id.desc()).limit(_limit(limit))
    ).all()
    names = {t.id: t.name for t in ctx.teams}
    items = []
    for e in rows:
        url = None
        if e.entity_id and e.action != "deleted":
            if e.entity_type in links.ENTITY_VIEWS and e.entity_type != "user":
                url = links.entity_url(e.entity_type, e.entity_id)
            elif e.entity_type == "scorecard":
                url = links.scorecard_url(e.entity_id)
        items.append(
            {
                "when": format_short(e.created_at, ctx.tz), "who": e.actor_name,
                "action": e.action, "kind": ENTITY_TYPES.get(e.entity_type, (e.entity_type,))[0],
                "what": e.entity_label, "changes": list(e.changes or []),
                "team": names.get(e.team_id), "url": url,
            }
        )
    return _page(total, items, {"days": days})


def _snippet(text: Optional[str], needle: str) -> Optional[str]:
    if not text:
        return None
    at = text.casefold().find(needle.casefold())
    if at < 0:
        return None
    start = max(0, at - 60)
    return ("..." if start else "") + text[start : at + len(needle) + 100].replace("\n", " ")


@tool(
    "search_everything",
    """Keyword search across rock, issue and to-do titles and notes, rock milestones, measurable
    names and seat titles. Use it when the user asks 'when did we talk about X' or names a topic
    without saying which kind of record. Not a meaning search: it matches the words you give.""",
    text=Param("string", "Word or phrase to find.", required=True),
    team=TEAM_PARAM,
)
def search_everything(ctx: ChatContext, text: str, team=None) -> dict[str, Any]:
    ids = [t.id for t in _teams(ctx, team)]
    pattern = _like(text)
    hits: list[dict[str, Any]] = []

    def add(kind, record_id, title, team_name, field, source, url):
        hits.append({"type": kind, "id": record_id, "title": title, "team": team_name,
                     "matched_in": field, "snippet": _snippet(source, text), "url": url})

    for model, kind, label in ((Rock, "rock", "rock"), (Issue, "issue", "issue"), (Todo, "todo", "to-do")):
        for r in ctx.db.scalars(
            select(model).where(
                model.team_id.in_(ids),
                or_(model.title.ilike(pattern, escape="\\"), model.notes.ilike(pattern, escape="\\")),
            ).options(joinedload(model.team)).order_by(model.title).limit(SEARCH_PER_TYPE)
        ).unique():
            in_title = text.casefold() in r.title.casefold()
            add(label, r.id, r.title, r.team.name, "title" if in_title else "notes",
                None if in_title else r.notes, links.entity_url(kind, r.id))
    for m in ctx.db.scalars(
        select(RockMilestone).join(Rock, RockMilestone.rock_id == Rock.id)
        .where(Rock.team_id.in_(ids),
               or_(RockMilestone.title.ilike(pattern, escape="\\"),
                   RockMilestone.notes.ilike(pattern, escape="\\")))
        .options(joinedload(RockMilestone.rock).joinedload(Rock.team)).limit(SEARCH_PER_TYPE)
    ).unique():
        in_title = text.casefold() in m.title.casefold()
        add("rock milestone", m.rock.id, f"{m.title} (milestone of '{m.rock.title}')",
            m.rock.team.name, "title" if in_title else "notes", None if in_title else m.notes,
            links.entity_url("rock", m.rock.id))
    for m in ctx.db.scalars(
        select(Measurable).join(Scorecard, Measurable.scorecard_id == Scorecard.id)
        .where(Scorecard.team_id.in_(ids), Measurable.name.ilike(pattern, escape="\\"))
        .options(joinedload(Measurable.scorecard).joinedload(Scorecard.team)).limit(SEARCH_PER_TYPE)
    ).unique():
        add("measurable", m.id, m.name, m.scorecard.team.name, "title", None,
            links.scorecard_url(m.scorecard.id, m.id))
    for s in ctx.db.scalars(
        select(Seat).where(Seat.team_id.in_(ids), Seat.title.ilike(pattern, escape="\\"))
        .options(joinedload(Seat.team)).limit(SEARCH_PER_TYPE)
    ).unique():
        add("seat", s.id, s.title, s.team.name, "title", None, links.entity_url("seat", s.id))
    return _page(len(hits), hits)


# --- Showing a page -------------------------------------------------------------

_VIEW_STATUSES = {
    "rocks": tuple(s.value for s in RockStatus),
    "todos": tuple(s.value for s in TodoStatus),
    "issues": tuple(s.value for s in IssueStatus),
    "meetings": tuple(s.value for s in MeetingStatus),
}
_FOCUS_MODELS = {"rock": Rock, "todo": Todo, "issue": Issue, "meeting": Meeting, "seat": Seat}


@tool(
    "open_page",
    """Build a link to a page of the app, optionally filtered, so the user can see the records
    themselves. Use it after you've answered, to give 'see them all' links, or when the user
    asks to be taken somewhere. Set navigate=true ONLY when the user explicitly asked to go to or
    open the page; otherwise it is shown as a button. Never write URLs yourself.""",
    view=Param("string", "Which page.", required=True,
               enum=("rocks", "todos", "issues", "meetings", "scorecards", "seats", "vto", "activity")),
    team=TEAM_PARAM,
    owner=Param("string", f"rocks and todos only. {PERSON_PARAM}"),
    status=Param("string", "rocks, todos, issues, meetings: a status valid for that page."),
    quarter=Param("string", "rocks only: like 2026-Q4."),
    overdue=Param("boolean", "todos only: overdue ones."),
    text=Param("string", "issues only: words in the title."),
    date_from=Param("string", "meetings only: YYYY-MM-DD."),
    date_to=Param("string", "meetings only: YYYY-MM-DD."),
    focus_kind=Param("string", "Highlight one record on its page.", enum=tuple(_FOCUS_MODELS)),
    focus_id=Param("string", "The record's id (with focus_kind)."),
    label=Param("string", "Button text, e.g. 'See the 3 off-track rocks'."),
    navigate=Param("boolean", "True only if the user explicitly asked to be taken there."),
)
def open_page(
    ctx: ChatContext, view: str, team=None, owner=None, status=None, quarter=None,
    overdue=None, text=None, date_from=None, date_to=None, focus_kind=None, focus_id=None,
    label=None, navigate=None,
) -> dict[str, Any]:
    if bool(focus_kind) != bool(focus_id):
        raise ToolError("Give both focus_kind and focus_id, or neither.")
    if focus_kind:
        model = _FOCUS_MODELS[focus_kind]
        found = ctx.db.scalar(
            select(model.id).where(model.id == _uuid(focus_id, "focus_id"),
                                   model.team_id.in_(ctx.team_ids))
        )
        if found is None:
            raise ToolError("No such record on the user's teams.")
        url = links.entity_url(focus_kind, focus_id)
    else:
        filters: dict[str, Any] = {}
        if team:
            picked = _teams(ctx, team)
            filters["team"] = picked[0].id if len(picked) == 1 else "all"
        if status:
            allowed = _VIEW_STATUSES.get(view)
            if allowed is None or status not in allowed:
                raise ToolError(
                    f"status doesn't apply to the {view} page"
                    + (f"; use one of: {', '.join(allowed)}." if allowed else ".")
                )
        if owner:
            filters["owner"] = _person(ctx, owner).id
        for key, value in (("status", status), ("quarter", quarter), ("q", text),
                           ("from", date_from), ("to", date_to)):
            if value:
                filters[key] = value
        if overdue:
            filters["overdue"] = 1
        if date_from:
            _date(date_from, "date_from")
        if date_to:
            _date(date_to, "date_to")
        try:
            url = links.list_url(view, **filters)
        except ValueError as exc:
            raise ToolError(f"Those filters don't apply to the {view} page: {exc}") from None
    if not links.is_safe_internal_url(url):  # belt and braces: should never happen
        raise ToolError("Could not build a safe link.")
    return {"url": url, "label": label or f"Open {view}", "navigate": bool(navigate)}

