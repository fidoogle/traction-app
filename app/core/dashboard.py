"""What the Dashboard shows, by role. No AI: plain queries, so it works offline.

Everything is limited to `team_ids` (the page's current team, or every team the
user may work in) and, for the management and roll-up parts, to teams the user
administers. The role rules mirror the weekly summary email (app/core/digest.py):

  viewer      health of their team(s); they own nothing, so no "my week"
  member      "my week" (what they own) + team health
  team admin  the same, plus a "needs attention" panel for each team they administer
  admin       the same; under "All teams" also a church-wide roll-up, including
              who has the most overdue work (people data, but never People
              Analyzer entries or personnel notes)
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.digest import MAX_ITEMS, TeamSummary, _latest_results, _team_summary, current_quarter
from app.core.due_emails import due_label
from app.core.ops import build_ops
from app.core.links import entity_url, list_url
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
    Todo,
    TodoStatus,
    User,
    UserRole,
)
from app.models.scorecard import SCORECARD_WEEKS

QUIET_DAYS = 30  # a team with no changes this long is flagged in the roll-up
TOP_PEOPLE = 5


@dataclass
class MyWeek:
    todos: list[dict] = field(default_factory=list)
    todos_more: int = 0
    rocks: list[dict] = field(default_factory=list)
    milestones: list[dict] = field(default_factory=list)
    off_goal: list[dict] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.todos or self.rocks or self.milestones or self.off_goal)


@dataclass
class TeamHealth:
    team: Team
    summary: TeamSummary
    vacant_seats: int
    next_meeting: Optional[Meeting]

    @property
    def rocks_label(self) -> str:
        return f"{self.summary.rocks_done}/{self.summary.rocks_total}"


@dataclass
class TeamAttention:
    """What a team admin should look at on one team they administer."""

    team: Team
    overdue_by_person: list[dict] = field(default_factory=list)
    off_track_rocks: list[dict] = field(default_factory=list)
    scorecard_gaps: list[dict] = field(default_factory=list)
    vacant_seats: list[dict] = field(default_factory=list)
    next_meeting: Optional[Meeting] = None
    open_issues: int = 0
    health: Optional["TeamHealth"] = None

    @property
    def is_empty(self) -> bool:
        return not (
            self.overdue_by_person or self.off_track_rocks or self.scorecard_gaps or self.vacant_seats
        )


@dataclass
class Rollup:
    """Church-wide view for an admin looking at "All teams"."""

    no_meeting: list[Team] = field(default_factory=list)
    quiet: list[Team] = field(default_factory=list)
    people: list[dict] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.no_meeting or self.quiet or self.people)


@dataclass
class Dashboard:
    my_week: Optional[MyWeek] = None
    health: list[TeamHealth] = field(default_factory=list)
    attention: list[TeamAttention] = field(default_factory=list)
    rollup: Optional[Rollup] = None
    ops: Optional[object] = None  # the admin's usage and email strip (app/core/ops.py)


# --- pieces -----------------------------------------------------------------


def _my_week(db: Session, user: User, team_ids: list, today: date, results: list[dict]) -> MyWeek:
    quarter = current_quarter(today)
    week = MyWeek()

    todos = db.scalars(
        select(Todo)
        .where(Todo.owner_id == user.id, Todo.status == TodoStatus.OPEN, Todo.team_id.in_(team_ids))
        .options(joinedload(Todo.team))
        .order_by(Todo.due_date.is_(None), Todo.due_date, Todo.title)
    ).unique().all()
    week.todos = [
        {
            "title": t.title,
            "team": t.team,
            "when": due_label(t.due_date, today) if t.due_date else "no due date",
            "overdue": bool(t.due_date and t.due_date < today),
            "url": entity_url("todo", t.id),
            "notes": t.notes,
        }
        for t in todos[:MAX_ITEMS]
    ]
    week.todos_more = max(0, len(todos) - MAX_ITEMS)

    rocks = db.scalars(
        select(Rock)
        .where(
            Rock.owner_id == user.id,
            Rock.team_id.in_(team_ids),
            Rock.quarter == quarter,
            Rock.status == RockStatus.OFF_TRACK,
        )
        .options(joinedload(Rock.team))
        .order_by(Rock.title)
    ).unique().all()
    week.rocks = [
        {"title": r.title, "team": r.team, "url": entity_url("rock", r.id), "notes": r.notes} for r in rocks
    ]

    late = db.execute(
        select(RockMilestone, Rock)
        .join(Rock, RockMilestone.rock_id == Rock.id)
        .where(
            Rock.owner_id == user.id,
            Rock.team_id.in_(team_ids),
            Rock.quarter == quarter,
            Rock.status != RockStatus.DONE,
            RockMilestone.completed_at.is_(None),
            RockMilestone.due_date < today,
        )
        .options(joinedload(Rock.team))
        .order_by(RockMilestone.due_date, RockMilestone.title)
    ).unique().all()
    week.milestones = [
        {
            "title": m.title,
            "rock": r.title,
            "team": r.team,
            "when": due_label(m.due_date, today),
            "url": entity_url("rock", r.id),
            "notes": m.notes,
        }
        for m, r in late[:MAX_ITEMS]
    ]

    teams = {t.id: t for t in db.scalars(select(Team).where(Team.id.in_(team_ids)))}
    week.off_goal = [
        {
            "name": r["name"],
            "actual": r["actual"],
            "goal": r["goal"],
            "team": teams[r["team_id"]],
            "url": list_url("scorecards", team=r["team_id"]),
        }
        for r in results
        if r["owner_id"] == user.id and not r["met"]
    ]
    return week


def _next_meetings(db: Session, team_ids: list) -> dict[uuid.UUID, Meeting]:
    now = datetime.now(timezone.utc)
    found: dict[uuid.UUID, Meeting] = {}
    for m in db.scalars(
        select(Meeting)
        .where(
            Meeting.team_id.in_(team_ids),
            Meeting.status == MeetingStatus.SCHEDULED,
            Meeting.scheduled_start >= now,
        )
        .order_by(Meeting.scheduled_start)
    ):
        found.setdefault(m.team_id, m)
    return found


def _vacant_seats(db: Session, team_ids: list) -> dict[uuid.UUID, list[Seat]]:
    found: dict[uuid.UUID, list[Seat]] = {}
    for seat in db.scalars(
        select(Seat).where(Seat.team_id.in_(team_ids), Seat.user_id.is_(None)).order_by(Seat.title)
    ):
        found.setdefault(seat.team_id, []).append(seat)
    return found


def _scorecard_gaps(db: Session, team_ids: list, today: date) -> dict[uuid.UUID, list[dict]]:
    """Measurables on a team's running scorecard with no result for the latest
    finished week (or the running week, in week 1)."""
    cards = db.scalars(
        select(Scorecard)
        .where(Scorecard.team_id.in_(team_ids))
        .options(
            joinedload(Scorecard.measurables).joinedload(Measurable.scorecard_entries),
            joinedload(Scorecard.measurables).joinedload(Measurable.owner),
        )
    ).unique().all()
    found: dict[uuid.UUID, list[dict]] = {}
    for card in cards:
        if not card.start_date <= today <= card.end_date:
            continue
        week = min(SCORECARD_WEEKS, (today - card.start_date).days // 7 + 1)
        check = week - 1 if week > 1 else week
        for m in card.measurables:
            if any(e.week_number == check for e in m.scorecard_entries):
                continue
            found.setdefault(card.team_id, []).append(
                {"name": m.name, "owner": m.owner, "url": list_url("scorecards", team=card.team_id)}
            )
    return found


def _health(db: Session, teams: list[Team], today: date, results: list[dict]) -> list[TeamHealth]:
    ids = [t.id for t in teams]
    quarter = current_quarter(today)
    meetings = _next_meetings(db, ids)
    vacant = _vacant_seats(db, ids)
    return [
        TeamHealth(
            team=t,
            summary=_team_summary(db, t, quarter, today, [r for r in results if r["team_id"] == t.id]),
            vacant_seats=len(vacant.get(t.id, [])),
            next_meeting=meetings.get(t.id),
        )
        for t in teams
    ]


def _overdue_by_person(db: Session, team_ids: list, today: date) -> dict[uuid.UUID, list[dict]]:
    """Per team: people with overdue open To-Dos, most first."""
    rows = db.execute(
        select(Todo.team_id, User, func.count())
        .join(User, User.id == Todo.owner_id)
        .where(Todo.team_id.in_(team_ids), Todo.status == TodoStatus.OPEN, Todo.due_date < today)
        .group_by(Todo.team_id, User.id)
        .order_by(func.count().desc(), User.name)
    ).all()
    found: dict[uuid.UUID, list[dict]] = {}
    for team_id, person, count in rows:
        found.setdefault(team_id, []).append(
            {"person": person, "count": count, "url": list_url("todos", overdue=1, owner=person.id, team=team_id)}
        )
    return found


def _attention(db: Session, teams: list[Team], today: date) -> list[TeamAttention]:
    ids = [t.id for t in teams]
    quarter = current_quarter(today)
    overdue = _overdue_by_person(db, ids, today)
    gaps = _scorecard_gaps(db, ids, today)
    vacant = _vacant_seats(db, ids)
    meetings = _next_meetings(db, ids)
    off_track: dict[uuid.UUID, list[Rock]] = {}
    for rock in db.scalars(
        select(Rock)
        .where(Rock.team_id.in_(ids), Rock.quarter == quarter, Rock.status == RockStatus.OFF_TRACK)
        .options(joinedload(Rock.owner))
        .order_by(Rock.title)
    ).unique():
        off_track.setdefault(rock.team_id, []).append(rock)
    issues = dict(
        db.execute(
            select(Issue.team_id, func.count())
            .where(Issue.team_id.in_(ids), Issue.status == IssueStatus.OPEN)
            .group_by(Issue.team_id)
        ).all()
    )
    return [
        TeamAttention(
            team=t,
            overdue_by_person=overdue.get(t.id, []),
            off_track_rocks=[
                {"title": r.title, "owner": r.owner, "url": entity_url("rock", r.id), "notes": r.notes}
                for r in off_track.get(t.id, [])
            ],
            scorecard_gaps=gaps.get(t.id, []),
            vacant_seats=[
                {"title": s.title, "url": entity_url("seat", s.id)} for s in vacant.get(t.id, [])
            ],
            next_meeting=meetings.get(t.id),
            open_issues=issues.get(t.id, 0),
        )
        for t in teams
    ]


def _rollup(db: Session, teams: list[Team], today: date) -> Rollup:
    ids = [t.id for t in teams]
    meetings = _next_meetings(db, ids)
    cutoff = datetime.now(timezone.utc) - timedelta(days=QUIET_DAYS)
    active = set(
        db.scalars(
            select(ActivityLog.team_id).where(ActivityLog.team_id.in_(ids), ActivityLog.created_at >= cutoff)
        )
    )
    quarter = current_quarter(today)

    # Per person: overdue To-Dos, off-track Rocks this quarter, across these teams.
    people: dict[uuid.UUID, dict] = {}

    def row(person: User) -> dict:
        return people.setdefault(person.id, {"person": person, "overdue": 0, "off_track": 0})

    for person, count in db.execute(
        select(User, func.count())
        .join(Todo, Todo.owner_id == User.id)
        .where(Todo.team_id.in_(ids), Todo.status == TodoStatus.OPEN, Todo.due_date < today)
        .group_by(User.id)
    ):
        row(person)["overdue"] = count
    for person, count in db.execute(
        select(User, func.count())
        .join(Rock, Rock.owner_id == User.id)
        .where(Rock.team_id.in_(ids), Rock.quarter == quarter, Rock.status == RockStatus.OFF_TRACK)
        .group_by(User.id)
    ):
        row(person)["off_track"] = count
    ranked = sorted(people.values(), key=lambda p: (-(p["overdue"] + p["off_track"]), p["person"].name))
    for p in ranked:
        p["todos_url"] = list_url("todos", overdue=1, owner=p["person"].id)
        p["rocks_url"] = list_url("rocks", status="off_track", quarter=quarter, owner=p["person"].id)
    return Rollup(
        no_meeting=[t for t in teams if t.id not in meetings],
        quiet=[t for t in teams if t.id not in active],
        people=ranked[:TOP_PEOPLE],
    )


# --- entry point ------------------------------------------------------------


def build_dashboard(
    db: Session,
    user: User,
    scope_teams: list[Team],
    admin_team_ids: set[uuid.UUID],
    all_teams: bool,
    today: date,
) -> Dashboard:
    """`scope_teams` are the teams the page shows (already limited to what the user
    may reach); `all_teams` says the admin chose "All teams"."""
    dash = Dashboard()
    if not scope_teams:
        return dash
    ids = [t.id for t in scope_teams]
    results = _latest_results(db, ids, today)

    if user.role != UserRole.VIEWER:  # viewers own nothing
        dash.my_week = _my_week(db, user, ids, today, results)
    dash.health = _health(db, scope_teams, today, results)

    managed = [t for t in scope_teams if t.id in admin_team_ids]
    if user.role == UserRole.ADMIN and all_teams:
        dash.rollup = _rollup(db, scope_teams, today)  # the whole church, then each team below
        dash.ops = build_ops(db, user)
    if managed:
        dash.attention = _attention(db, managed, today)
        by_team = {h.team.id: h for h in dash.health}
        for a in dash.attention:
            a.health = by_team.get(a.team.id)
    return dash
