"""Who is asking, and what they may see.

A ChatContext carries the user and the teams they can reach (the same rule as
the web UI: app/core/team_access.py). Tools only ever query inside
`team_ids`, and the database session is a read-only transaction, so even a
bug in a tool can't change anything.
"""

import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterator, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.org_time import tz_of
from app.core.team_access import accessible_teams
from app.db import SessionLocal
from app.models import Team, TeamMembership, User, UserRole


@dataclass
class ChatContext:
    db: Session
    user: User
    teams: list[Team]
    tz: ZoneInfo
    today: date
    _people: Optional[list[User]] = field(default=None, repr=False)

    @property
    def team_ids(self) -> list[uuid.UUID]:
        return [t.id for t in self.teams]

    @property
    def is_admin(self) -> bool:
        return self.user.role == UserRole.ADMIN

    @property
    def quarter(self) -> str:
        return f"{self.today.year}-Q{(self.today.month - 1) // 3 + 1}"

    def people(self) -> list[User]:
        """Everyone on any of the user's teams (and the user), by name. This is who
        the chat may name, filter by, or list; nobody else in the organization."""
        if self._people is None:
            on_a_team = select(TeamMembership.user_id).where(
                TeamMembership.team_id.in_(self.team_ids)
            )
            self._people = list(
                self.db.scalars(
                    select(User)
                    .where(User.org_id == self.user.org_id)
                    .where((User.id.in_(on_a_team)) | (User.id == self.user.id))
                    .options(selectinload(User.memberships).joinedload(TeamMembership.team))
                    .order_by(User.name)
                )
            )
        return self._people

    @classmethod
    def build(cls, db: Session, user: User) -> "ChatContext":
        tz = tz_of(user.organization.timezone)
        return cls(
            db=db,
            user=user,
            teams=accessible_teams(db, user),
            tz=tz,
            today=datetime.now(tz).date(),
        )

    @classmethod
    @contextmanager
    def open(cls, user_id: uuid.UUID) -> Iterator["ChatContext"]:
        """A context on its own short-lived, READ ONLY database session.

        SET TRANSACTION must be the first statement; it lasts only for this
        transaction, so it can't leak to the connection's next user. Nothing here
        commits, and closing the session rolls back.
        """
        with SessionLocal() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            user = db.scalar(
                select(User).where(User.id == user_id).options(joinedload(User.organization))
            )
            if user is None:
                raise LookupError("user not found")
            yield cls.build(db, user)
