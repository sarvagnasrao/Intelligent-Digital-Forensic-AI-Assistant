"""Persistent local AI chat history models."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AIChatMessage(Base):
    """One persisted message in a case-scoped AI assistant conversation."""

    __tablename__ = "ai_chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="analysis")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_ai_chat_case_message", "case_id", "id"),
    )


class CaseMemory(Base):
    """Structured, persistent case memory derived from investigator messages."""

    __tablename__ = "case_memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    memory_type: Mapped[str] = mapped_column(String(24), nullable=False, default="statement")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    extracted_identifiers: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    superseded_by_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("case_memories.id", ondelete="SET NULL"), nullable=True
    )
    correction_of_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("case_memories.id", ondelete="SET NULL"), nullable=True
    )
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_message_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("ai_chat_messages.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_case_memory_case_status", "case_id", "status"),
    )


class CaseMemoryLead(Base):
    """Explicit dependency tracking between structured case memory and leads."""

    __tablename__ = "case_memory_leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    memory_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("case_memories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    finding_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("findings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    relation: Mapped[str] = mapped_column(String(32), nullable=False, default="supports")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("memory_id", "finding_id", name="uq_case_memory_lead"),
        Index("ix_case_memory_lead_memory", "memory_id"),
        Index("ix_case_memory_lead_finding", "finding_id"),
    )
