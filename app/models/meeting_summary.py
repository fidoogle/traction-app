import uuid
from datetime import datetime
from typing import Any, List, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPKMixin


class MeetingSummary(UUIDPKMixin, Base):
    """The AI's recap of one meeting, made from a transcript an admin uploaded.

    Only the recap is kept. The transcript itself is never stored anywhere (see
    app/core/meeting_recap.py); to make a new recap the admin uploads it again.
    `steps` is a list of {"step": index into meeting_session.STEPS, "summary": text},
    `decisions` a list of short strings. `approximate` is true when the transcript had
    no times, so the model had to guess which step each topic belonged to.
    """

    __tablename__ = "meeting_summaries"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    steps: Mapped[List[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    decisions: Mapped[List[str]] = mapped_column(JSONB, nullable=False, default=list)
    approximate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    model: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    generated_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Set when an admin changes the text by hand.
    edited_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    meeting: Mapped["Meeting"] = relationship(back_populates="summary")
    generated_by: Mapped[Optional["User"]] = relationship()
