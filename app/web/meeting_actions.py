"""Acting on what the AI suggested after a meeting (see MeetingProposal).

Accepting a suggestion does exactly what the person could do by hand on the Rocks, Issues
and To-Dos pages, with the same checks and side effects: the person must administer the
team, owners must be on the team, the activity log records who did it (the session is
stamped with the signed-in user), and the assignment and off-track emails go out as usual.
The AI never calls anything here: only a click by a team admin does.
"""

import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.core.alert_emails import goes_off_track, send_rock_off_track
from app.core.assignment_emails import new_event_id, send_rock_assigned, send_todo_assigned, should_notify
from app.core.links import entity_url
from app.models import Issue, IssueStatus, Meeting, MeetingProposal, Rock, RockStatus, Todo, TodoStatus, User
from app.models.meeting_proposal import (
    ACCEPTED,
    CLOSE_ISSUE,
    CLOSE_TODO,
    DISMISSED,
    NEW_ISSUE,
    NEW_ROCK,
    NEW_TODO,
    PENDING,
    ROCK_STATUS,
)
from app.web.team_context import TeamContext


class ProposalError(Exception):
    """The suggestion can't be applied as asked. The message is shown on its card."""


def _title(text: str) -> str:
    text = " ".join((text or "").split())
    if not text or len(text) > 255:
        raise ProposalError("Give it a title of up to 255 characters.")
    return text


def _owner(team, owner_id: str) -> uuid.UUID:
    try:
        wanted = uuid.UUID(owner_id)
    except (ValueError, AttributeError):
        raise ProposalError("Choose who it belongs to.") from None
    if wanted not in {u.id for u in team.members}:
        raise ProposalError("That person isn't on this team.")
    return wanted


def _stale(db: Session, proposal: MeetingProposal, user: User, what: str) -> ProposalError:
    """The record the suggestion was about has changed since: drop the suggestion."""
    proposal.status = DISMISSED
    proposal.decided_by_id, proposal.decided_at = user.id, datetime.now(timezone.utc)
    db.commit()
    return ProposalError(f"{what} has changed since this suggestion was made, so it was dismissed.")


def dismiss(db: Session, proposal: MeetingProposal, user: User) -> None:
    if proposal.status != PENDING:
        raise ProposalError("That suggestion has already been dealt with.")
    proposal.status = DISMISSED
    proposal.decided_by_id, proposal.decided_at = user.id, datetime.now(timezone.utc)
    db.commit()


def accept(
    db: Session,
    proposal: MeetingProposal,
    meeting: Meeting,
    user: User,
    team_ctx: TeamContext,
    background_tasks: BackgroundTasks,
    *,
    title: str = "",
    owner_id: str = "",
    due_date: str = "",
    quarter: str = "",
) -> None:
    """Do what the suggestion says, then mark it accepted. Fields are what the admin left in
    the card's form, which may differ from what the AI proposed."""
    team_ctx.require_admin(meeting.team_id)
    if proposal.status != PENDING:
        raise ProposalError("That suggestion has already been dealt with.")
    team = team_ctx.get_team(meeting.team_id)
    kind = proposal.kind
    notify: Optional[Any] = None

    if kind == NEW_TODO:
        due: Optional[date] = None
        if due_date.strip():
            try:
                due = date.fromisoformat(due_date.strip())
            except ValueError:
                raise ProposalError("That due date isn't valid.") from None
        todo = Todo(team_id=team.id, title=_title(title), owner_id=_owner(team, owner_id), due_date=due)
        db.add(todo)
        db.flush()
        proposal.title, proposal.owner_id, proposal.due_date = todo.title, todo.owner_id, due
        proposal.result_url = entity_url("todo", todo.id)
        if should_notify(None, todo.owner_id):
            notify = (send_todo_assigned, todo.id)
    elif kind == NEW_ISSUE:
        issue = Issue(team_id=team.id, title=_title(title), priority=0)
        db.add(issue)
        db.flush()
        proposal.title = issue.title
        proposal.result_url = entity_url("issue", issue.id)
    elif kind == NEW_ROCK:
        quarter = quarter.strip()
        if not quarter or len(quarter) > 10:
            raise ProposalError("Give the quarter, like 2026-Q4.")
        rock = Rock(team_id=team.id, owner_id=_owner(team, owner_id), title=_title(title),
                    quarter=quarter, status=RockStatus.ON_TRACK)
        db.add(rock)
        db.flush()
        proposal.title, proposal.owner_id = rock.title, rock.owner_id
        proposal.result_url = entity_url("rock", rock.id)
        if should_notify(None, rock.owner_id):
            notify = (send_rock_assigned, rock.id)
    elif kind == CLOSE_ISSUE:
        issue = db.get(Issue, proposal.target_id)
        if issue is None or issue.team_id != team.id or issue.status != IssueStatus.OPEN:
            raise _stale(db, proposal, user, "That issue")
        issue.status = IssueStatus.RESOLVED
        proposal.result_url = entity_url("issue", issue.id)
    elif kind == CLOSE_TODO:
        todo = db.get(Todo, proposal.target_id)
        if todo is None or todo.team_id != team.id or todo.status != TodoStatus.OPEN:
            raise _stale(db, proposal, user, "That to-do")
        todo.status = TodoStatus.DONE
        proposal.result_url = entity_url("todo", todo.id)
    elif kind == ROCK_STATUS:
        rock = db.get(Rock, proposal.target_id)
        new_status = RockStatus(proposal.new_status)
        if rock is None or rock.team_id != team.id or rock.status == new_status:
            raise _stale(db, proposal, user, "That rock")
        previous, rock.status = rock.status, new_status
        proposal.result_url = entity_url("rock", rock.id)
        if goes_off_track(previous, new_status):
            notify = (send_rock_off_track, rock.id)
    else:  # pragma: no cover - kinds are checked when the suggestions are saved
        raise ProposalError("This kind of suggestion isn't supported.")

    proposal.status = ACCEPTED
    proposal.decided_by_id, proposal.decided_at = user.id, datetime.now(timezone.utc)
    db.commit()
    if notify is not None:
        task, record_id = notify
        background_tasks.add_task(task, record_id, user.id, new_event_id())
