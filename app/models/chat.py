import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPKMixin


class ChatThread(UUIDPKMixin, Base):
    """One conversation with the chat assistant. Private to the person who started it:
    every query filters on user_id. Deleted with the person, and pruned by age."""

    __tablename__ = "chat_threads"

    org_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="New chat")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ChatMessage.seq",
    )


class ChatMessage(UUIDPKMixin, Base):
    """One message in the exact shape the Claude API takes (`role` + `content` blocks).

    Assistant content is stored as returned (thinking blocks included) and sent back
    unchanged, which the API requires. `kind` says what it is for display and limits:
    "question" (what the person typed), "assistant" (the model's reply, possibly with
    tool calls), or "tool_results" (our answers to those calls, sent as a user turn).
    """

    __tablename__ = "chat_messages"
    __table_args__ = (UniqueConstraint("thread_id", "seq", name="uq_chat_message_thread_seq"),)

    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    model: Mapped[Optional[str]] = mapped_column(String(100))
    # Token use of the API call that produced this message (assistant messages).
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    thread: Mapped["ChatThread"] = relationship(back_populates="messages")
