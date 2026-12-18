import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPKMixin

# A Rock that needs more checkpoints than this is really two Rocks.
MAX_MILESTONES = 10


class RockMilestone(UUIDPKMixin, Base):
    __tablename__ = "rock_milestones"

    rock_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("rocks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Set when the milestone is checked off (NULL = not done yet).
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    notes: Mapped[Optional[str]] = mapped_column(Text)
    # Optional target date (NULL = none). Open milestones past it count as overdue.
    due_date: Mapped[Optional[date]] = mapped_column(Date)

    rock: Mapped["Rock"] = relationship(back_populates="milestones")
    completed_by: Mapped[Optional["User"]] = relationship()

    @property
    def is_done(self) -> bool:
        return self.completed_at is not None

    def is_overdue(self, today: date) -> bool:
        return self.due_date is not None and not self.is_done and self.due_date < today
