"""Milestones inside a Rock: reading the form's list, and keeping the Rock's
status in step with them.

The status rule: checking off the last open milestone marks the Rock done; unchecking any
milestone on a done Rock puts it back to on track. A Rock with no milestones
is untouched, and an admin can always set the status by hand (off track is
only ever a person's call).
"""

from datetime import datetime, timezone

from fastapi import HTTPException

from app.models import MAX_MILESTONES, Rock, RockMilestone, RockStatus, User, UserRole

TITLE_MAX = 255


def can_check_milestones(rock: Rock, user: User, can_admin: bool) -> bool:
    """The Rock's owner, or an admin of its team (viewers never)."""
    if user.role == UserRole.VIEWER:
        return False
    return can_admin or rock.owner_id == user.id


def apply_milestone_form(rock: Rock, ids: list[str], titles: list[str]) -> bool:
    """Make rock.milestones match the submitted list. Returns True if anything
    changed (a title, the order, or a milestone added or removed).

    ids[i] is the existing milestone's id, or empty for a new one. A blank
    title drops that milestone. Done/not-done state is never changed here.
    """
    if len(ids) != len(titles):
        raise HTTPException(status_code=422)
    rows = []
    for raw_id, raw_title in zip(ids, titles):
        title = raw_title.strip()
        if not title:
            continue
        if len(title) > TITLE_MAX:
            raise HTTPException(status_code=422)
        rows.append((raw_id.strip(), title))
    if len(rows) > MAX_MILESTONES:
        raise HTTPException(
            status_code=422,
            detail=f"A rock can have at most {MAX_MILESTONES} milestones - split it into two rocks.",
        )

    existing = {str(m.id): m for m in rock.milestones}
    before = [(str(m.id), m.title) for m in rock.milestones]
    kept: list[RockMilestone] = []
    seen: set[str] = set()
    for position, (raw_id, title) in enumerate(rows):
        if raw_id:
            milestone = existing.get(raw_id)
            if milestone is None or raw_id in seen:
                raise HTTPException(status_code=422)
            seen.add(raw_id)
            milestone.title = title
        else:
            milestone = RockMilestone(title=title)
        milestone.position = position
        kept.append(milestone)

    rock.milestones[:] = kept  # anything left out is deleted (delete-orphan)
    after = [(str(m.id) if m.id else "", m.title) for m in kept]
    return before != after


def set_done(milestone: RockMilestone, done: bool, user: User) -> bool:
    """Check or uncheck one milestone. Returns True if its state changed."""
    if done == milestone.is_done:
        return False
    milestone.completed_at = datetime.now(timezone.utc) if done else None
    milestone.completed_by_id = user.id if done else None
    return True


def status_after_toggle(rock: Rock, done: bool) -> None:
    """Apply the status rule after one milestone was checked or unchecked."""
    if done and rock.milestones and all(m.is_done for m in rock.milestones):
        rock.status = RockStatus.DONE
    elif not done and rock.status == RockStatus.DONE:
        rock.status = RockStatus.ON_TRACK


def status_after_edit(rock: Rock) -> None:
    """Apply the status rule after the milestone list itself was edited
    (e.g. adding an open milestone to a done rock reopens it)."""
    if not rock.milestones:
        return
    if all(m.is_done for m in rock.milestones):
        rock.status = RockStatus.DONE
    elif rock.status == RockStatus.DONE:
        rock.status = RockStatus.ON_TRACK
