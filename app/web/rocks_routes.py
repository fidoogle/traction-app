import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_db
from app.core.alert_emails import goes_off_track, send_rock_off_track
from app.core.assignment_emails import new_event_id, send_rock_assigned, should_notify
from app.models import Rock, RockStatus, Team, User
from app.models.enums import status_order
from app.web.deeplinks import parse_enum, parse_uuid, resolve_scope
from app.web.deps import get_current_user_web, get_team_context
from app.web import rock_milestones
from app.web.notes import clean_notes, notes_form_response
from app.web.team_context import TeamContext, require_member, team_people
from app.web.templates import templates

router = APIRouter(prefix="/rocks")


def _rocks_query(team_ids: list[uuid.UUID]):
    return (
        select(Rock)
        .where(Rock.team_id.in_(team_ids))
        .options(joinedload(Rock.owner), joinedload(Rock.team), selectinload(Rock.milestones))
        .order_by(status_order(Rock.status), Rock.quarter.desc(), Rock.title)
    )


def _current_quarter() -> str:
    today = date.today()
    return f"{today.year}-Q{(today.month - 1) // 3 + 1}"


def _get_rock(db: Session, rock_id: uuid.UUID, team_ctx: TeamContext) -> Rock:
    # Any of the user's teams, not just the current one (see scorecard_routes).
    rock = db.scalar(_rocks_query(team_ctx.team_ids).where(Rock.id == rock_id))
    if rock is None:
        raise HTTPException(status_code=404)
    return rock


def _validate_fields(
    team_ctx: TeamContext,
    team_id: uuid.UUID,
    owner_id: uuid.UUID,
    title: str,
    quarter: str,
    keep_owner: uuid.UUID | None = None,
) -> tuple[Team, str, str]:
    team = team_ctx.get_team(team_id)
    require_member(team, owner_id, keep=keep_owner)
    title = title.strip()
    quarter = quarter.strip()
    if not title or len(title) > 255 or not quarter or len(quarter) > 10:
        raise HTTPException(status_code=422)
    return team, title, quarter


def _row_response(request: Request, current_user: User, rock: Rock, expanded: bool = False):
    return templates.TemplateResponse(
        request,
        "rocks/_row.html",
        {
            "current_user": current_user,
            "rock": rock,
            "RockStatus": RockStatus,
            # Keep the milestone list open after someone ticks one.
            "expanded": expanded,
        },
    )


@router.get("")
def list_rocks(
    request: Request,
    status: Optional[str] = None,
    quarter: Optional[str] = None,
    owner: Optional[str] = None,
    team: Optional[str] = None,
    focus: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    # ?status= ?quarter= ?owner= ?team= narrow the list; ?focus= highlights one
    # rock (see app/web/deeplinks.py and app/core/links.py).
    scope = resolve_scope(db, team_ctx, Rock, team, focus)
    query = _rocks_query(scope.team_ids)
    if (wanted := parse_enum(RockStatus, status)) is not None:
        query = query.where(Rock.status == wanted)
        scope.filters.append(f"Status: {wanted.value.replace('_', ' ')}")
    if quarter and quarter.strip():
        query = query.where(Rock.quarter == quarter.strip()[:10])
        scope.filters.append(f"Quarter: {quarter.strip()[:10]}")
    if (owner_id := parse_uuid(owner)) is not None:
        person = db.scalar(select(User).where(User.id == owner_id, User.org_id == current_user.org_id))
        if person is not None:
            query = query.where(Rock.owner_id == owner_id)
            scope.filters.append(f"Owner: {person.name}")
    rocks = db.scalars(query).unique().all()
    default_team = team_ctx.default_team(current_user.team_id)
    return scope.finish(templates.TemplateResponse(
        request,
        "rocks/list.html",
        {
            "current_user": current_user,
            "filters": scope.filters,
            "rocks": rocks,
            "teams": team_ctx.admin_teams,
            "default_team_id": default_team.id if default_team else None,
            "users": team_people(db, team_ctx),
            "default_quarter": _current_quarter(),
            "RockStatus": RockStatus,
        },
    ))


@router.post("")
def create_rock(
    request: Request,
    background_tasks: BackgroundTasks,
    team_id: uuid.UUID = Form(...),
    owner_id: uuid.UUID = Form(...),
    title: str = Form(...),
    quarter: str = Form(...),
    status: RockStatus = Form(RockStatus.ON_TRACK),
    milestone_id: list[str] = Form(default=[]),
    milestone_title: list[str] = Form(default=[]),
    milestone_due: list[str] = Form(default=[]),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    team_ctx.require_admin(team_id)
    team, title, quarter = _validate_fields(team_ctx, team_id, owner_id, title, quarter)

    rock = Rock(team_id=team.id, owner_id=owner_id, title=title, quarter=quarter, status=status)
    rock_milestones.apply_milestone_form(rock, milestone_id, milestone_title, milestone_due)
    db.add(rock)
    db.commit()
    if should_notify(None, owner_id):
        background_tasks.add_task(send_rock_assigned, rock.id, current_user.id, new_event_id())
    if goes_off_track(None, status):
        background_tasks.add_task(send_rock_off_track, rock.id, current_user.id, new_event_id())
    return _row_response(request, current_user, _get_rock(db, rock.id, team_ctx))


@router.get("/{rock_id}")
def get_rock_row(
    request: Request,
    rock_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    return _row_response(request, current_user, _get_rock(db, rock_id, team_ctx))


@router.get("/{rock_id}/edit")
def edit_rock_form(
    request: Request,
    rock_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    team_ctx.require_admin(rock.team_id)
    return templates.TemplateResponse(
        request,
        "rocks/_edit.html",
        {
            "current_user": current_user,
            "rock": rock,
            "teams": team_ctx.admin_teams,
            "users": team_people(db, team_ctx, keep_ids=[rock.owner_id]),
            "RockStatus": RockStatus,
        },
    )


@router.put("/{rock_id}")
def update_rock(
    request: Request,
    background_tasks: BackgroundTasks,
    rock_id: uuid.UUID,
    team_id: uuid.UUID = Form(...),
    owner_id: uuid.UUID = Form(...),
    title: str = Form(...),
    quarter: str = Form(...),
    status: RockStatus = Form(...),
    milestone_id: list[str] = Form(default=[]),
    milestone_title: list[str] = Form(default=[]),
    milestone_due: list[str] = Form(default=[]),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    team_ctx.require_admin(rock.team_id)
    team_ctx.require_admin(team_id)
    # The owner may stay even if they've left the rock's team - but not when
    # moving the rock to another team, where they must be a member.
    team, title, quarter = _validate_fields(
        team_ctx,
        team_id,
        owner_id,
        title,
        quarter,
        keep_owner=rock.owner_id if team_id == rock.team_id else None,
    )

    previous_owner, previous_status = rock.owner_id, rock.status
    rock.team_id = team.id
    rock.owner_id = owner_id
    rock.title = title
    rock.quarter = quarter
    rock.status = status
    milestones_changed = rock_milestones.apply_milestone_form(rock, milestone_id, milestone_title, milestone_due)
    # Editing the list moves the status along with it - unless the admin just
    # chose a status themselves.
    if milestones_changed and status == previous_status:
        rock_milestones.status_after_edit(rock)
    status = rock.status
    db.commit()
    if should_notify(previous_owner, owner_id):
        background_tasks.add_task(send_rock_assigned, rock_id, current_user.id, new_event_id())
    if goes_off_track(previous_status, status):
        background_tasks.add_task(send_rock_off_track, rock_id, current_user.id, new_event_id())
    db.expire_all()
    return _row_response(request, current_user, _get_rock(db, rock_id, team_ctx))


@router.patch("/{rock_id}/status")
def update_rock_status(
    request: Request,
    background_tasks: BackgroundTasks,
    rock_id: uuid.UUID,
    status: RockStatus = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    team_ctx.require_admin(rock.team_id)

    previous_status = rock.status
    rock.status = status
    db.commit()
    if goes_off_track(previous_status, status):
        background_tasks.add_task(send_rock_off_track, rock_id, current_user.id, new_event_id())
    db.refresh(rock)
    return _row_response(request, current_user, rock)


@router.patch("/{rock_id}/milestones/{milestone_id}")
def set_milestone_done(
    request: Request,
    rock_id: uuid.UUID,
    milestone_id: uuid.UUID,
    done: bool = Form(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    """Check or uncheck one milestone: the Rock's owner or a team admin."""
    rock = _get_rock(db, rock_id, team_ctx)
    if not rock_milestones.can_check_milestones(rock, current_user, team_ctx.can_admin(rock.team_id)):
        raise HTTPException(status_code=403)
    milestone = next((m for m in rock.milestones if m.id == milestone_id), None)
    if milestone is None:
        raise HTTPException(status_code=404)
    if rock_milestones.set_done(milestone, done, current_user):
        rock_milestones.status_after_toggle(rock, done)
    db.commit()
    db.expire_all()
    return _row_response(request, current_user, _get_rock(db, rock_id, team_ctx), expanded=True)


def _get_milestone(rock: Rock, milestone_id: uuid.UUID):
    milestone = next((m for m in rock.milestones if m.id == milestone_id), None)
    if milestone is None:
        raise HTTPException(status_code=404)
    return milestone


@router.get("/{rock_id}/milestones/{milestone_id}/notes")
def get_milestone_notes(
    request: Request,
    rock_id: uuid.UUID,
    milestone_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    milestone = _get_milestone(rock, milestone_id)
    return notes_form_response(
        request,
        subject=f"{rock.title} - {milestone.title}",
        url=f"/rocks/{rock.id}/milestones/{milestone.id}/notes",
        row_id=f"rock-row-{rock.id}",
        notes=milestone.notes,
        can_edit=team_ctx.can_admin(rock.team_id),
    )


@router.put("/{rock_id}/milestones/{milestone_id}/notes")
def update_milestone_notes(
    request: Request,
    rock_id: uuid.UUID,
    milestone_id: uuid.UUID,
    notes: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    team_ctx.require_admin(rock.team_id)
    _get_milestone(rock, milestone_id).notes = clean_notes(notes)
    db.commit()
    db.expire_all()
    # Keep the milestone list open so the editor sees the icon update in place.
    return _row_response(request, current_user, _get_rock(db, rock_id, team_ctx), expanded=True)


@router.delete("/{rock_id}")
def delete_rock(
    rock_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    team_ctx.require_admin(rock.team_id)
    db.delete(rock)
    db.commit()
    return Response(status_code=200)


@router.get("/{rock_id}/notes")
def get_rock_notes(
    request: Request,
    rock_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    return notes_form_response(
        request,
        subject=rock.title,
        url=f"/rocks/{rock.id}/notes",
        row_id=f"rock-row-{rock.id}",
        notes=rock.notes,
        can_edit=team_ctx.can_admin(rock.team_id),
    )


@router.put("/{rock_id}/notes")
def update_rock_notes(
    request: Request,
    rock_id: uuid.UUID,
    notes: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
    team_ctx: TeamContext = Depends(get_team_context),
):
    rock = _get_rock(db, rock_id, team_ctx)
    team_ctx.require_admin(rock.team_id)
    rock.notes = clean_notes(notes)
    db.commit()
    db.expire_all()
    return _row_response(request, current_user, _get_rock(db, rock_id, team_ctx))
