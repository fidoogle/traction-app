import uuid
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_db
from app.core.assignment_emails import new_event_id, send_todo_assigned, should_notify
from app.models import Issue, Team, Todo, TodoStatus, User, UserRole
from app.models.enums import status_order
from app.core.org_time import tz_of
from app.web.deeplinks import parse_enum, parse_uuid, resolve_scope
from app.web.deps import get_current_user_web, get_team_context
from app.web.notes import clean_notes, notes_form_response
from app.web.team_context import TeamContext, require_member, team_people
from app.web.templates import templates

router = APIRouter(prefix="/todos")


def _todos_query(team_ids: list[uuid.UUID]):
    return (
        select(Todo)
        .where(Todo.team_id.in_(team_ids))
        .options(joinedload(Todo.owner), joinedload(Todo.issue), joinedload(Todo.team))
        .order_by(
            status_order(Todo.status), Todo.due_date.is_(None), Todo.due_date, Todo.title
        )
    )


def _get_todo(db: Session, todo_id: uuid.UUID, team_ctx: TeamContext) -> Todo:
    # Any of the user's teams, not just the current one (see scorecard_routes).
    todo = db.scalar(_todos_query(team_ctx.team_ids).where(Todo.id == todo_id))
    if todo is None:
        raise HTTPException(status_code=404)
    return todo


def _team_issues(db: Session, team_ctx: TeamContext):
    return db.scalars(
        select(Issue).where(Issue.team_id.in_(team_ctx.team_ids)).order_by(Issue.title)
    ).all()


def _resolve_issue_id(
    db: Session, issue_id: Optional[str], team: Team
) -> Optional[uuid.UUID]:
    """The related issue, which must be on the to-do's own team."""
    if not issue_id:
        return None
    resolved = uuid.UUID(issue_id)
    issue = db.get(Issue, resolved)
    if issue is None or issue.team_id != team.id:
        raise HTTPException(status_code=404)
    return resolved


def _row_response(request: Request, current_user: User, todo: Todo):
    return templates.TemplateResponse(
        request,
        "todos/_row.html",
        {"current_user": current_user, "todo": todo, "TodoStatus": TodoStatus},
    )


@router.get("")
def list_todos(
    request: Request,
    status: Optional[str] = None,
    owner: Optional[str] = None,
    overdue: Optional[str] = None,
    team: Optional[str] = None,
    focus: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    # ?status= ?owner= ?overdue=1 ?team= narrow the list; ?focus= highlights one
    # to-do (see app/web/deeplinks.py and app/core/links.py).
    scope = resolve_scope(db, team_ctx, Todo, team, focus)
    query = _todos_query(scope.team_ids)
    if (wanted := parse_enum(TodoStatus, status)) is not None:
        query = query.where(Todo.status == wanted)
        scope.filters.append(f"Status: {wanted.value}")
    if (owner_id := parse_uuid(owner)) is not None:
        person = db.scalar(select(User).where(User.id == owner_id, User.org_id == current_user.org_id))
        if person is not None:
            query = query.where(Todo.owner_id == owner_id)
            scope.filters.append(f"Owner: {person.name}")
    if overdue in ("1", "true", "yes"):
        today = datetime.now(tz_of(current_user.organization.timezone)).date()
        query = query.where(Todo.status == TodoStatus.OPEN, Todo.due_date < today)
        scope.filters.append("Overdue")
    todos = db.scalars(query).unique().all()
    default_team = team_ctx.default_team(current_user.team_id)
    return scope.finish(templates.TemplateResponse(
        request,
        "todos/list.html",
        {
            "current_user": current_user,
            "filters": scope.filters,
            "todos": todos,
            "teams": team_ctx.teams,
            "default_team_id": default_team.id if default_team else None,
            "people": team_people(db, team_ctx),
            "org_issues": _team_issues(db, team_ctx),
            "TodoStatus": TodoStatus,
        },
    ))


@router.post("")
def create_todo(
    request: Request,
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    team_id: uuid.UUID = Form(...),
    owner_id: uuid.UUID = Form(...),
    issue_id: Optional[str] = Form(default=None),
    due_date: Optional[date] = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    if current_user.role == UserRole.VIEWER:
        raise HTTPException(status_code=403)
    team = team_ctx.get_team(team_id)
    require_member(team, owner_id)
    title = title.strip()
    if not title or len(title) > 255:
        raise HTTPException(status_code=422)
    resolved_issue_id = _resolve_issue_id(db, issue_id, team)

    todo = Todo(
        team_id=team.id,
        title=title,
        owner_id=owner_id,
        issue_id=resolved_issue_id,
        due_date=due_date,
    )
    db.add(todo)
    db.commit()
    if should_notify(None, owner_id):
        background_tasks.add_task(send_todo_assigned, todo.id, current_user.id, new_event_id())
    return _row_response(request, current_user, _get_todo(db, todo.id, team_ctx))


@router.patch("/{todo_id}/status")
def update_todo_status(
    request: Request,
    todo_id: uuid.UUID,
    status: TodoStatus = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    todo = _get_todo(db, todo_id, team_ctx)
    if not _can_edit_todo(current_user, team_ctx, todo):
        raise HTTPException(status_code=403)

    todo.status = status
    db.commit()
    db.refresh(todo)
    return _row_response(request, current_user, todo)


@router.get("/{todo_id}")
def get_todo_row(
    request: Request,
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    return _row_response(request, current_user, _get_todo(db, todo_id, team_ctx))


@router.get("/{todo_id}/edit")
def edit_todo_form(
    request: Request,
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    todo = _get_todo(db, todo_id, team_ctx)
    team_ctx.require_admin(todo.team_id)
    return templates.TemplateResponse(
        request,
        "todos/_edit.html",
        {
            "current_user": current_user,
            "todo": todo,
            "teams": team_ctx.admin_teams,
            "people": team_people(db, team_ctx, keep_ids=[todo.owner_id]),
            "org_issues": _team_issues(db, team_ctx),
            "TodoStatus": TodoStatus,
        },
    )


@router.put("/{todo_id}")
def update_todo(
    request: Request,
    background_tasks: BackgroundTasks,
    todo_id: uuid.UUID,
    title: str = Form(...),
    team_id: uuid.UUID = Form(...),
    owner_id: uuid.UUID = Form(...),
    issue_id: Optional[str] = Form(default=None),
    due_date: Optional[date] = Form(default=None),
    status: TodoStatus = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    todo = _get_todo(db, todo_id, team_ctx)
    team_ctx.require_admin(todo.team_id)
    team_ctx.require_admin(team_id)
    title = title.strip()
    if not title or len(title) > 255:
        raise HTTPException(status_code=422)
    team = team_ctx.get_team(team_id)
    # The owner may stay even if they've left the team - but not when the
    # to-do moves to another team, where they must be a member.
    require_member(team, owner_id, keep=todo.owner_id if team.id == todo.team_id else None)
    resolved_issue_id = _resolve_issue_id(db, issue_id, team)

    previous_owner = todo.owner_id
    todo.title = title
    todo.team_id = team.id
    todo.owner_id = owner_id
    todo.issue_id = resolved_issue_id
    todo.due_date = due_date
    todo.status = status
    db.commit()
    if should_notify(previous_owner, owner_id):
        background_tasks.add_task(send_todo_assigned, todo_id, current_user.id, new_event_id())
    db.expire_all()
    return _row_response(request, current_user, _get_todo(db, todo_id, team_ctx))


@router.delete("/{todo_id}")
def delete_todo(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    todo = _get_todo(db, todo_id, team_ctx)
    team_ctx.require_admin(todo.team_id)
    db.delete(todo)
    db.commit()
    return Response(status_code=200)


def _can_edit_todo(current_user: User, team_ctx: TeamContext, todo: Todo) -> bool:
    # Admins of the to-do's team: any to-do. Members: only their own (same
    # rule as status).
    return team_ctx.can_admin(todo.team_id) or (
        current_user.role == UserRole.MEMBER and todo.owner_id == current_user.id
    )


@router.get("/{todo_id}/notes")
def get_todo_notes(
    request: Request,
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    todo = _get_todo(db, todo_id, team_ctx)
    return notes_form_response(
        request,
        subject=todo.title,
        url=f"/todos/{todo.id}/notes",
        row_id=f"todo-row-{todo.id}",
        notes=todo.notes,
        can_edit=_can_edit_todo(current_user, team_ctx, todo),
    )


@router.put("/{todo_id}/notes")
def update_todo_notes(
    request: Request,
    todo_id: uuid.UUID,
    notes: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    todo = _get_todo(db, todo_id, team_ctx)
    if not _can_edit_todo(current_user, team_ctx, todo):
        raise HTTPException(status_code=403)
    todo.notes = clean_notes(notes)
    db.commit()
    db.expire_all()
    return _row_response(request, current_user, _get_todo(db, todo_id, team_ctx))
