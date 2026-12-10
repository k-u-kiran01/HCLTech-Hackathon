"""
Synchronous CRUD helpers and ORM-to-Pydantic converters (Agent 1).

Keeping database queries and JSON/Enum conversion logic in one place ensures:
1. String columns in SQLite are always converted back into strict Pydantic Enums
   (`IngestionStatus(row.status)`, `InputType(row.input_type)`).
2. JSON Text columns are safely serialized/deserialized without duplicating code
   across API routers.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.db.models import Conversation, Message, Repository, RevokedToken, User, utcnow
from app.schemas.auth import UserPublic
from app.schemas.rag import (
    AnalysisFinding,
    ChatResponse,
    Citation,
    ConversationSummary,
    ConversationTurn,
    ResponseStatus,
    StoredMessage,
    ToolCallTrace,
)
from app.schemas.repository import (
    HealthCheckResult,
    IngestionStatus,
    InputType,
    ModalityAvailability,
    RepoContext,
    RepositoryManifest,
    RepositoryStatusResponse,
)

logger = logging.getLogger(__name__)

# Statuses that indicate an ingestion job was mid-flight when the server exited.
IN_PROGRESS_STATUSES = (
    IngestionStatus.QUEUED.value,
    IngestionStatus.ACQUIRING.value,
    IngestionStatus.PREPROCESSING.value,
    IngestionStatus.INDEXING.value,
)


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    """Parse a JSON Text column, returning `default` if empty or malformed."""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("Failed to decode stored JSON column; returning default.")
        return default


# ---------------------------------------------------------------------------
# User & Token Revocation CRUD
# ---------------------------------------------------------------------------
def get_user_by_id(db: Session, user_id: str) -> Optional[User]:
    return db.get(User, user_id)


def get_user_by_username(db: Session, username: str) -> Optional[User]:
    stmt = select(User).where(User.username == username)
    return db.execute(stmt).scalar_one_or_none()


def get_user_by_email(db: Session, email: str) -> Optional[User]:
    stmt = select(User).where(User.email == email.lower())
    return db.execute(stmt).scalar_one_or_none()


def get_user_by_identifier(db: Session, identifier: str) -> Optional[User]:
    """Find a user by either their exact username or lowercase email address."""
    cleaned = identifier.strip()
    stmt = select(User).where(
        or_(User.username == cleaned, User.email == cleaned.lower())
    )
    return db.execute(stmt).scalar_one_or_none()


def create_user(db: Session, *, username: str, email: str, password_hash: str) -> User:
    user = User(
        username=username.strip(),
        email=email.strip().lower(),
        password_hash=password_hash,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def user_to_public(user: User) -> UserPublic:
    return UserPublic(
        user_id=user.user_id,
        username=user.username,
        email=user.email,
        created_at=user.created_at,
    )


def is_token_revoked(db: Session, jti: str) -> bool:
    return db.get(RevokedToken, jti) is not None


def revoke_token(db: Session, *, jti: str, expires_at: datetime) -> None:
    """Record a JWT `jti` as revoked (idempotent if already revoked)."""
    existing = db.get(RevokedToken, jti)
    if existing is None:
        db.add(RevokedToken(jti=jti, expires_at=expires_at))
        db.commit()


# ---------------------------------------------------------------------------
# Repository CRUD & Converters
# ---------------------------------------------------------------------------
def create_repository(
    db: Session,
    *,
    repo_id: Optional[str] = None,
    owner_user_id: str,
    name: str,
    input_type: InputType,
    source_url: Optional[str] = None,
    branch: Optional[str] = None,
    include_paths: Optional[list[str]] = None,
) -> Repository:
    """Create a new repository row in the initial `QUEUED` state."""
    kwargs: dict[str, Any] = {
        "owner_user_id": owner_user_id,
        "name": name,
        "input_type": input_type.value,
        "source_url": source_url,
        "branch": branch,
        "include_paths_json": json.dumps(include_paths or []),
        "status": IngestionStatus.QUEUED.value,
    }
    if repo_id is not None:
        kwargs["repo_id"] = repo_id
    repo = Repository(**kwargs)
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return repo


def get_repository(db: Session, repo_id: str) -> Optional[Repository]:
    return db.get(Repository, repo_id)


def list_repositories_for_user(db: Session, owner_user_id: str) -> list[Repository]:
    stmt = (
        select(Repository)
        .where(Repository.owner_user_id == owner_user_id)
        .order_by(Repository.created_at.desc())
    )
    return list(db.execute(stmt).scalars().all())


def update_repository_manifest_metadata(
    db: Session,
    repo_id: str,
    manifest: RepositoryManifest,
) -> Optional[Repository]:
    """Persist repository metadata discovered during acquisition (branch, SHA, license, file counts)."""
    repo = db.get(Repository, repo_id)
    if repo is None:
        return None
    repo.branch = manifest.branch or repo.branch
    repo.commit_sha = manifest.commit_sha
    repo.license_name = manifest.license_name
    repo.total_files = manifest.total_files_included
    repo.category_counts_json = json.dumps(manifest.category_counts)
    repo.updated_at = utcnow()
    db.commit()
    db.refresh(repo)
    return repo


def update_repository_status(
    db: Session,
    repo_id: str,
    status: IngestionStatus,
    *,
    health: Optional[HealthCheckResult] = None,
    error_message: Optional[str] = None,
) -> Optional[Repository]:
    """Update a repository's ingestion status, optional health payload, and error message."""
    repo = db.get(Repository, repo_id)
    if repo is None:
        return None
    repo.status = status.value
    if health is not None:
        repo.health_json = health.model_dump_json()
        # If the pipeline reported a fatal error inside HealthCheckResult, surface it on the row too.
        if health.error_message and error_message is None:
            repo.error_message = health.error_message
    if error_message is not None:
        repo.error_message = error_message
    repo.updated_at = utcnow()
    db.commit()
    db.refresh(repo)
    return repo


def mark_interrupted_repositories_failed(db: Session) -> int:
    """
    On server startup, any repository still in an in-progress ingestion state
    could not have a live worker thread anymore, so mark it `FAILED`.
    """
    stmt = select(Repository).where(Repository.status.in_(IN_PROGRESS_STATUSES))
    rows = list(db.execute(stmt).scalars().all())
    now = utcnow()
    for row in rows:
        row.status = IngestionStatus.FAILED.value
        row.error_message = "Ingestion interrupted by server restart."
        row.updated_at = now
    if rows:
        db.commit()
    return len(rows)


def _parse_health(row: Repository) -> Optional[HealthCheckResult]:
    """Deserialize `health_json` into a validated HealthCheckResult (or None)."""
    if not row.health_json:
        return None
    try:
        return HealthCheckResult.model_validate_json(row.health_json)
    except Exception:  # noqa: BLE001
        logger.warning("Could not validate stored health_json for repo %s", row.repo_id)
        return None


def repo_to_status_response(row: Repository) -> RepositoryStatusResponse:
    """Convert a SQLite `Repository` ORM row to the REST API `RepositoryStatusResponse`."""
    category_counts = _safe_json_loads(row.category_counts_json, {})
    return RepositoryStatusResponse(
        repo_id=row.repo_id,
        owner_user_id=row.owner_user_id,
        name=row.name,
        status=IngestionStatus(row.status),
        input_type=InputType(row.input_type),
        source_url=row.source_url,
        branch=row.branch,
        commit_sha=row.commit_sha,
        license_name=row.license_name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        total_files=row.total_files,
        category_counts=category_counts if isinstance(category_counts, dict) else {},
        health=_parse_health(row),
        error_message=row.error_message,
    )


def repo_to_context(row: Repository) -> RepoContext:
    """
    Build the typed `RepoContext` passed to Agent 3's orchestrator.
    Includes modality availability and ingestion limitations from `health_json`.
    """
    category_counts = _safe_json_loads(row.category_counts_json, {})
    health = _parse_health(row)
    return RepoContext(
        repo_id=row.repo_id,
        owner_user_id=row.owner_user_id,
        name=row.name,
        status=IngestionStatus(row.status),
        source_url=row.source_url,
        branch=row.branch,
        commit_sha=row.commit_sha,
        license_name=row.license_name,
        category_counts=category_counts if isinstance(category_counts, dict) else {},
        modalities=health.modalities if health else ModalityAvailability(),
        limitations=list(health.limitations) if health else [],
    )


# ---------------------------------------------------------------------------
# Conversation & Message CRUD
# ---------------------------------------------------------------------------
def get_conversation(
    db: Session,
    *,
    conversation_id: str,
    repo_id: str,
    owner_user_id: str,
) -> Optional[Conversation]:
    """Fetch a conversation only if it belongs to BOTH the specified repo and user."""
    stmt = select(Conversation).where(
        Conversation.conversation_id == conversation_id,
        Conversation.repo_id == repo_id,
        Conversation.owner_user_id == owner_user_id,
    )
    return db.execute(stmt).scalar_one_or_none()


def create_conversation(
    db: Session,
    *,
    repo_id: str,
    owner_user_id: str,
    title: str,
) -> Conversation:
    conv = Conversation(
        repo_id=repo_id,
        owner_user_id=owner_user_id,
        title=title[:255],
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


def get_recent_conversation_turns(
    db: Session,
    conversation_id: str,
    limit: int,
) -> list[ConversationTurn]:
    """
    Return the last `limit` messages of a conversation, ordered oldest-first
    as required by contract §4.2.
    """
    if limit <= 0:
        return []
    # Fetch the newest `limit` rows descending, then reverse to chronological order.
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    rows = list(db.execute(stmt).scalars().all())
    rows.reverse()
    return [
        ConversationTurn(
            role=row.role,
            content=row.content,
            timestamp=row.created_at,
        )
        for row in rows
    ]


def save_chat_exchange(
    db: Session,
    *,
    conversation: Conversation,
    user_query: str,
    assistant_response: ChatResponse,
) -> tuple[Message, Message]:
    """
    Persist both the user's message and the orchestrator's assistant response
    in a single transaction, updating the conversation's `updated_at` timestamp.
    """
    user_ts = utcnow()
    user_msg = Message(
        conversation_id=conversation.conversation_id,
        role="user",
        content=user_query,
        created_at=user_ts,
    )
    assistant_ts = assistant_response.created_at or utcnow()
    # Ensure assistant timestamp is never strictly earlier than the user message
    # so `order_by=Message.created_at` preserves conversational order.
    if assistant_ts < user_ts:
        assistant_ts = user_ts

    assistant_msg = Message(
        conversation_id=conversation.conversation_id,
        role="assistant",
        content=assistant_response.answer,
        status=assistant_response.status.value,
        investigation_type=assistant_response.investigation_type.value,
        citations_json=json.dumps(
            [c.model_dump(mode="json") for c in assistant_response.citations],
            default=str,
        ),
        findings_json=json.dumps(
            [f.model_dump(mode="json") for f in assistant_response.findings],
            default=str,
        ),
        tool_trace_json=json.dumps(
            [t.model_dump(mode="json") for t in assistant_response.tool_trace],
            default=str,
        ),
        budget_usage_json=assistant_response.budget_usage.model_dump_json(),
        limitations_json=json.dumps(assistant_response.limitations, default=str),
        created_at=assistant_ts,
    )
    conversation.updated_at = utcnow()
    db.add(user_msg)
    db.add(assistant_msg)
    db.commit()
    return user_msg, assistant_msg


def list_conversations_for_repo(
    db: Session,
    *,
    repo_id: str,
    owner_user_id: str,
) -> list[ConversationSummary]:
    """Load all conversations (and their ordered messages) for a repo owned by `owner_user_id`."""
    stmt = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(
            Conversation.repo_id == repo_id,
            Conversation.owner_user_id == owner_user_id,
        )
        .order_by(Conversation.updated_at.desc())
    )
    conversations = list(db.execute(stmt).scalars().all())
    return [conversation_to_summary(conv) for conv in conversations]


def message_to_stored_message(row: Message) -> StoredMessage:
    """Convert a SQLite `Message` row into the API `StoredMessage` schema."""
    raw_citations = _safe_json_loads(row.citations_json, [])
    raw_findings = _safe_json_loads(row.findings_json, [])
    raw_trace = _safe_json_loads(row.tool_trace_json, [])

    citations = [Citation.model_validate(item) for item in raw_citations if isinstance(item, dict)]
    findings = [AnalysisFinding.model_validate(item) for item in raw_findings if isinstance(item, dict)]
    tool_trace = [ToolCallTrace.model_validate(item) for item in raw_trace if isinstance(item, dict)]
    status = ResponseStatus(row.status) if row.status else None

    return StoredMessage(
        message_id=row.message_id,
        role=row.role,
        content=row.content,
        citations=citations,
        findings=findings,
        tool_trace=tool_trace,
        status=status,
        created_at=row.created_at,
    )


def conversation_to_summary(conv: Conversation) -> ConversationSummary:
    return ConversationSummary(
        conversation_id=conv.conversation_id,
        repo_id=conv.repo_id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[message_to_stored_message(msg) for msg in conv.messages],
    )
