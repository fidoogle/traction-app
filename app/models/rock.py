import uuid
from typing import Optional

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPKMixin
from app.models.enums import RockStatus


class Rock(UUIDPKMixin, Base):
    __tablename__ = "rocks"

    team_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("teams.id"), nullable=False
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    quarter: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[RockStatus] = mapped_column(
        SAEnum(RockStatus, name="rock_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=RockStatus.ON_TRACK,
    )

    notes: Mapped[Optional[str]] = mapped_column(Text)

    team: Mapped["Team"] = relationship(back_populates="rocks")
    owner: Mapped["User"] = relationship(back_populates="rocks")
    milestones: Mapped[list["RockMilestone"]] = relationship(
        back_populates="rock",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RockMilestone.position",
    )

    @property
    def milestones_done(self) -> int:
        return sum(1 for m in self.milestones if m.is_done)

    def milestones_overdue(self, today) -> int:
        return sum(1 for m in self.milestones if m.is_overdue(today))
