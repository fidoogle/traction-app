import uuid
from datetime import datetime
from typing import List, Optional

from sqlalchemy import DateTime, Enum as SAEnum, ForeignKey, Index, Integer, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPKMixin
from app.models.enums import MeetingStatus


class Meeting(UUIDPKMixin, Base):
    __tablename__ = "meetings"

    team_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("teams.id"), nullable=False
    )
    # When the meeting is (or was) due to start. Entered and shown in the
    # organization's time zone, stored in UTC.
    scheduled_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=90, server_default="90"
    )
    location: Mapped[Optional[str]] = mapped_column(String(255))
    # Calendar identity: calendars match an update or cancellation to the event
    # they already hold by this UID, and apply it if the sequence is higher.
    ical_uid: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, default=lambda: str(uuid.uuid4())
    )
    ical_sequence: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    status: Mapped[MeetingStatus] = mapped_column(
        SAEnum(MeetingStatus, name="meeting_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=MeetingStatus.SCHEDULED,
    )

    team: Mapped["Team"] = relationship(back_populates="meetings")

    # Live-meeting bookkeeping (see app/core/meeting_session.py). The admin runs
    # the meeting's six timed steps from the sidebar; the time each step took
    # is kept here so the Meetings page can show it afterwards.
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Set by the final Stop: every counter is frozen until Finish.
    stopped_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Furthest step reached (0-based); steps up to it can be (re)started.
    current_step: Mapped[Optional[int]] = mapped_column(SmallInteger)
    # The step whose clock is running, and since when (None when paused).
    running_step: Mapped[Optional[int]] = mapped_column(SmallInteger)
    running_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # Whole seconds banked per step, not counting the running stretch.
    step_seconds: Mapped[List[int]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # Decisions and notes the team wants kept with the meeting (shown on its recap page
    # and in the recap email).
    decisions: Mapped[Optional[str]] = mapped_column(Text)
    # Every stretch a step's clock ran, oldest first (see MeetingStepRun).
    step_runs: Mapped[List["MeetingStepRun"]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MeetingStepRun.started_at, MeetingStepRun.id",
    )
    # What the AI suggested doing about the team's lists (see MeetingProposal).
    proposals: Mapped[List["MeetingProposal"]] = relationship(
        back_populates="meeting",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="MeetingProposal.position",
    )
    # The AI recap made from an uploaded transcript, if one was made.
    summary: Mapped[Optional["MeetingSummary"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan", passive_deletes=True, uselist=False
    )


class MeetingStepRun(UUIDPKMixin, Base):
    """One stretch of a meeting step's clock: it ran from started_at until ended_at
    (None while it is still running). step_seconds on the meeting is the sum of these
    per step; this keeps *when*, so a recording or transcript can later be lined up
    with the step that was under way."""

    __tablename__ = "meeting_step_runs"
    __table_args__ = (Index("ix_meeting_step_runs_meeting_id", "meeting_id"),)

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False
    )
    step: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    meeting: Mapped["Meeting"] = relationship(back_populates="step_runs")
