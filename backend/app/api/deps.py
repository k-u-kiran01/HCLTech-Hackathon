"""
Reusable repository ownership and readiness guard dependencies (Agent 1).

Contract §7 requires repository-level authorization on EVERY repo-scoped endpoint:
- Non-existent repository -> HTTP 404 `NOT_FOUND`
- Repository owned by another user -> HTTP 403 `FORBIDDEN_REPO_ACCESS`
- Repository still ingesting or failed -> HTTP 409 `REPO_NOT_READY`
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.api.errors import api_error
from app.db.crud import get_repository
from app.db.models import Repository, User
from app.schemas.rag import ErrorCode
from app.schemas.repository import IngestionStatus

READY_STATUSES = frozenset({
    IngestionStatus.READY,
    IngestionStatus.PARTIAL_READY,
})


def get_owned_repository(repo_id: str, user: User, db: Session) -> Repository:
    """
    Fetch `repo_id` and verify that it belongs to `user`.

    Raises:
        404 `NOT_FOUND` if the repository does not exist.
        403 `FORBIDDEN_REPO_ACCESS` if the repository belongs to a different user.
    """
    repo = get_repository(db, repo_id)
    if repo is None:
        raise api_error(
            404,
            ErrorCode.NOT_FOUND,
            f"Repository '{repo_id}' was not found.",
        )
    if repo.owner_user_id != user.user_id:
        raise api_error(
            403,
            ErrorCode.FORBIDDEN_REPO_ACCESS,
            "You do not have permission to access this repository.",
        )
    return repo


def require_ready(repo: Repository) -> Repository:
    """
    Ensure a repository has completed ingestion (`READY` or `PARTIAL_READY`)
    before allowing chat, analysis, or test-generation queries.

    Raises:
        409 `REPO_NOT_READY` if status is QUEUED, ACQUIRING, PREPROCESSING, INDEXING, or FAILED.
    """
    current_status = IngestionStatus(repo.status)
    if current_status not in READY_STATUSES:
        raise api_error(
            409,
            ErrorCode.REPO_NOT_READY,
            f"Repository '{repo.repo_id}' is not ready for queries (status: {current_status.value}).",
        )
    return repo
