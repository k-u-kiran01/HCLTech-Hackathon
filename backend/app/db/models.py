"""
SQLAlchemy 2.0 ORM models for CodeSense (Agent 1).

Tables (verified by `scripts/smoke_check.py`):
- `users`: registered accounts with bcrypt password hashes.
- `revoked_tokens`: JWT `jti` denylist populated on logout.
- `repositories`: single source of truth for repository metadata & ingestion status.
- `conversations`: per-repository chat sessions owned by a user.
- `messages`: individual user/assistant chat turns and structured RAG artifacts.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base
from app.schemas.repository import IngestionStatus


def utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def new_uuid_hex() -> str:
    """Generate a 32-character lowercase hexadecimal UUID (contract §3.1)."""
    return uuid.uuid4().hex


class UTCDateTime(TypeDecorator):
    """
    Custom SQLAlchemy column type that always stores and returns UTC-aware datetimes.

    SQLite stores timestamps as ISO text without preserving tzinfo on read in
    standard `DateTime(timezone=True)` columns. This decorator ensures every
    value bound to SQLite is normalized to UTC and every value read back has
    `tzinfo=timezone.utc`, preventing naive-vs-aware comparison bugs.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: Optional[datetime], dialect) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class User(Base):
    """Registered user account."""

    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid_hex)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    # Bidirectional relationship: User.repositories <-> Repository.owner
    repositories: Mapped[list["Repository"]] = relationship(
        "Repository",
        back_populates="owner",
        cascade="all, delete-orphan",
    )


class RevokedToken(Base):
    """
    Revoked JWT access token identifiers (`jti`).

    When a user logs out, their token's `jti` is recorded here so subsequent
    requests presenting that same JWT are rejected with HTTP 401.
    """

    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class Repository(Base):
    """
    Ingested repository record.

    This table is the SOLE source of truth for ingestion status (`status`) and
    health reports (`health_json`) — no separate `status.json` file exists.
    Enums (`input_type`, `status`) are stored as plain Strings holding `.value`.
    JSON blobs are stored as `Text`.
    """

    __tablename__ = "repositories"

    repo_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid_hex)
    owner_user_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    input_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    branch: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    commit_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    license_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    include_paths_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=IngestionStatus.QUEUED.value,
    )
    total_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    category_counts_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    health_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )

    # Bidirectional relationships
    owner: Mapped["User"] = relationship("User", back_populates="repositories")
    conversations: Mapped[list["Conversation"]] = relationship(
        "Conversation",
        back_populates="repository",
        cascade="all, delete-orphan",
    )


class Conversation(Base):
    """Multi-turn chat conversation scoped to one repository and one owner."""

    __tablename__ = "conversations"

    conversation_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid_hex)
    repo_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("repositories.repo_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    owner_user_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )

    # Bidirectional relationships
    repository: Mapped["Repository"] = relationship("Repository", back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        "Message",
        back_populates="conversation",
        order_by="Message.created_at",
        cascade="all, delete-orphan",
    )


class Message(Base):
    """
    Single chat turn (either `user` or `assistant`) inside a Conversation.

    Assistant messages also persist serialized JSON for citations, findings,
    tool execution trace, token/latency budget usage, and limitations so the
    UI can reload full evidence-grounded history.
    """

    __tablename__ = "messages"

    message_id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid_hex)
    conversation_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    investigation_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    citations_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    findings_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    tool_trace_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    budget_usage_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    limitations_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)

    # Bidirectional relationship
    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")
