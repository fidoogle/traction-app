import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Date, DateTime, ForeignKey, Index, SmallInteger, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPKMixin

# What a proposal suggests.
NEW_ROCK, NEW_ISSUE, NEW_TODO = "new_rock", "new_issue", "new_todo"
CLOSE_ISSUE, CLOSE_TODO, ROCK_STATUS = "close_issue", "close_todo", "rock_status"
PROPOSAL_KINDS = (NEW_ROCK, NEW_ISSUE, NEW_TODO, CLOSE_ISSUE, CLOSE_TODO, ROCK_STATUS)

PENDING, ACCEPTED, DISMISSED = "pending", "accepted", "dismissed"


class MeetingProposal(UUIDPKMixin, Base):
    """Something the AI suggests doing about the team's lists after a meeting: add a rock,
    issue or to-do, close an issue or to-do, or change a rock's status. It changes nothing
    until a team admin accepts it (the card on the meeting's recap page).

    `reason` is the AI's one-line why, in its own words (it is told not to quote the
    transcript, which is never stored). For the "close" and status kinds `target_id` is the
    existing record and `target_title` its title as shown to the AI; there is deliberately no
    foreign key, so a record deleted later doesn't take the history with it.
    """

    __tablename__ = "meeting_proposals"
    __table_args__ = (Index("ix_meeting_proposals_meeting_id", "meeting_id"),)

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255))
    owner_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    due_date: Mapped[Optional[date]] = mapped_column(Date)
    target_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    target_title: Mapped[Optional[str]] = mapped_column(String(255))
    new_status: Mapped[Optional[str]] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    step: Mapped[Optional[int]] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default=PENDING, server_default=PENDING)
    # What accepting did: the page of the new or changed record.
    result_url: Mapped[Optional[str]] = mapped_column(String(255))
    decided_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    meeting: Mapped["Meeting"] = relationship(back_populates="proposals")
    owner: Mapped[Optional["User"]] = relationship(foreign_keys=[owner_id])
    decided_by: Mapped[Optional["User"]] = relationship(foreign_keys=[decided_by_id])
