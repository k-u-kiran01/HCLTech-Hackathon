"""
Repository ingestion, status, listing, and artifact endpoints (Agent 1 — Contract §5.2 & §5.3).

Endpoints:
- POST /api/repository/ingest            -> 202 RepositoryIngestResponse
- GET  /api/repository/{repo_id}/status  -> 200 RepositoryStatusResponse
- GET  /api/repositories                 -> 200 RepositoryListResponse
- GET  /api/repository/{repo_id}/artifact -> 200 JSON lines or raw bytes with sandbox headers

Important architectural boundaries:
- Never imports `app.indexing` directly; obtains the ingestion pipeline strictly
  via `app.interfaces.load_ingestion_pipeline()`.
- All background work runs in synchronous functions using short-lived SQLAlchemy
  sessions so status transitions persist cleanly to SQLite.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.acquisition.github_cloner import validate_github_url
from app.acquisition.manifest import normalize_include_paths
from app.acquisition.service import acquire
from app.acquisition.zip_extractor import save_and_validate_upload_zip
from app.api.deps import get_owned_repository
from app.api.errors import api_error
from app.auth.security import get_current_user
from app.config import settings
from app.core.storage import ArtifactRoot, normalize_rel_path, safe_resolve
from app.db.crud import (
    create_repository,
    list_repositories_for_user,
    repo_to_status_response,
    update_repository_manifest_metadata,
    update_repository_status,
)
from app.db.database import SessionLocal, get_db
from app.db.models import User
from app.interfaces import load_ingestion_pipeline
from app.schemas.rag import ErrorCode
from app.schemas.repository import (
    HealthCheckResult,
    IngestionStatus,
    InputType,
    RepositoryIngestResponse,
    RepositoryListResponse,
    RepositoryStatusResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["Repositories"])

# Maximum number of lines returned per JSON artifact snippet request (contract §5.3).
MAX_ARTIFACT_LINES = 400

# Allowed rich media MIME types for raw artifact delivery; all other files serve as text/plain.
ARTIFACT_MIME_MAP = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
}

# Security headers attached to EVERY artifact response to prevent XSS / MIME sniffing.
ARTIFACT_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox",
}


def _status_callback(
    repo_id: str,
    new_status: IngestionStatus,
    health: Optional[HealthCheckResult],
    message: Optional[str],
) -> None:
    """
    Thread-safe status callback passed to Agent 2's ingestion pipeline.

    Opens its own short-lived SQLAlchemy Session, updates the repository row,
    commits, and NEVER raises (errors are logged and swallowed per contract §4.1).
    """
    db = SessionLocal()
    try:
        error_msg = message if new_status == IngestionStatus.FAILED else None
        update_repository_status(
            db,
            repo_id,
            new_status,
            health=health,
            error_message=error_msg,
        )
    except Exception:  # noqa: BLE001
        logger.exception("Status callback failed while updating repo_id=%s to %s", repo_id, new_status)
    finally:
        db.close()


def _run_ingestion_job(
    *,
    repo_id: str,
    owner_user_id: str,
    name: str,
    input_type: InputType,
    source_url: Optional[str],
    branch: Optional[str],
    zip_path: Optional[Path],
    include_paths: list[str],
) -> None:
    """
    Synchronous background ingestion worker scheduled by `POST /api/repository/ingest`.

    Lifecycle:
    QUEUED -> ACQUIRING -> acquire() -> update manifest metadata ->
    Agent 2 pipeline (PREPROCESSING -> INDEXING -> READY | PARTIAL_READY | FAILED).
    Any unexpected exception transitions the row cleanly to `FAILED`.
    """
    try:
        # Step 1: Transition DB status to ACQUIRING.
        db = SessionLocal()
        try:
            update_repository_status(db, repo_id, IngestionStatus.ACQUIRING)
        finally:
            db.close()

        # Step 2: Acquire files (clone or extract) and build manifest.json.
        manifest = acquire(
            repo_id=repo_id,
            owner_user_id=owner_user_id,
            name=name,
            input_type=input_type,
            source_url=source_url,
            branch=branch,
            zip_path=zip_path,
            include_paths=include_paths,
        )

        # Step 3: Save discovered metadata (commit SHA, branch, license, file counts) to SQLite.
        db = SessionLocal()
        try:
            update_repository_manifest_metadata(db, repo_id, manifest)
        finally:
            db.close()

        # Step 4: Hand off manifest to Agent 2's pipeline (or StubIngestionPipeline if unmerged).
        pipeline = load_ingestion_pipeline()
        health = pipeline.run(manifest, status_callback=_status_callback)

        # Step 5: Persist final pipeline status and HealthCheckResult JSON.
        db = SessionLocal()
        try:
            update_repository_status(
                db,
                repo_id,
                health.status,
                health=health,
                error_message=health.error_message,
            )
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Background ingestion failed for repo_id=%s", repo_id)
        db = SessionLocal()
        try:
            update_repository_status(
                db,
                repo_id,
                IngestionStatus.FAILED,
                error_message=str(exc),
            )
        except Exception:  # noqa: BLE001
            logger.exception("Failed to persist FAILED status for repo_id=%s", repo_id)
        finally:
            db.close()
    finally:
        # Ensure temporary upload is always cleaned up even if acquisition wasn't reached.
        if zip_path is not None and zip_path.exists():
            zip_path.unlink(missing_ok=True)


@router.post(
    "/repository/ingest",
    response_model=RepositoryIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def ingest_repository(
    background_tasks: BackgroundTasks,
    github_url: Optional[str] = Form(default=None),
    branch: Optional[str] = Form(default=None),
    file: Optional[UploadFile] = File(default=None),
    name: Optional[str] = Form(default=None),
    include_paths: Optional[str] = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RepositoryIngestResponse:
    """
    Queue a new repository for ingestion via either a public GitHub HTTPS URL OR a ZIP upload.

    Validation runs synchronously (invalid URLs, non-ZIPs, traversal/bomb ZIPs, and oversized
    uploads fail immediately with 400 or 413). Once accepted, returns HTTP 202 and runs
    cloning/extraction + indexing asynchronously in a background worker thread.
    """
    has_url = bool(github_url and github_url.strip())
    has_file = file is not None and bool(file.filename)

    if has_url == has_file:
        raise api_error(
            status.HTTP_400_BAD_REQUEST,
            ErrorCode.VALIDATION_ERROR,
            "Provide exactly one of 'github_url' or 'file' (not both and not neither).",
        )

    # Parse optional comma-separated `include_paths` and validate them as safe POSIX prefixes.
    raw_prefixes = [p.strip() for p in (include_paths or "").split(",") if p.strip()]
    normalized_prefixes = normalize_include_paths(raw_prefixes)

    repo_id = uuid.uuid4().hex
    clean_branch = branch.strip() if branch and branch.strip() else None
    clean_url: Optional[str] = None
    temp_zip_path: Optional[Path] = None

    if has_url:
        # Synchronous URL and branch allowlist check (raises 400 INVALID_GITHUB_URL if invalid).
        clean_url, derived_name = validate_github_url(github_url or "", branch=clean_branch)
        repo_name = (name or "").strip() or derived_name
        input_type = InputType.GITHUB_URL
    else:
        assert file is not None
        # Save and synchronously validate the uploaded ZIP (raises 413 or 400 if invalid/unsafe).
        temp_zip_path = settings.resolved_data_dir / "tmp_uploads" / f"{repo_id}.zip"
        save_and_validate_upload_zip(file, temp_zip_path)
        fallback_name = Path(file.filename or "uploaded-repo").stem or "uploaded-repo"
        repo_name = (name or "").strip() or fallback_name
        input_type = InputType.ZIP_UPLOAD

    # Create DB row in QUEUED state before scheduling background worker.
    repo = create_repository(
        db,
        repo_id=repo_id,
        owner_user_id=current_user.user_id,
        name=repo_name,
        input_type=input_type,
        source_url=clean_url,
        branch=clean_branch,
        include_paths=normalized_prefixes,
    )

    background_tasks.add_task(
        _run_ingestion_job,
        repo_id=repo.repo_id,
        owner_user_id=current_user.user_id,
        name=repo.name,
        input_type=input_type,
        source_url=clean_url,
        branch=clean_branch,
        zip_path=temp_zip_path,
        include_paths=normalized_prefixes,
    )

    return RepositoryIngestResponse(
        repo_id=repo.repo_id,
        name=repo.name,
        status=IngestionStatus.QUEUED,
        input_type=input_type,
        source_url=repo.source_url,
        branch=repo.branch,
        commit_sha=repo.commit_sha,
        license_name=repo.license_name,
        message="Repository queued for ingestion.",
    )


@router.get("/repository/{repo_id}/status", response_model=RepositoryStatusResponse)
def get_repository_status(
    repo_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RepositoryStatusResponse:
    """Return the current ingestion status and health check report from SQLite."""
    repo = get_owned_repository(repo_id, current_user, db)
    return repo_to_status_response(repo)


@router.get("/repositories", response_model=RepositoryListResponse)
def list_repositories(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RepositoryListResponse:
    """List all repositories owned by the authenticated user (wrapped object, never raw array)."""
    rows = list_repositories_for_user(db, current_user.user_id)
    return RepositoryListResponse(
        repositories=[repo_to_status_response(row) for row in rows]
    )


@router.get("/repository/{repo_id}/artifact")
def get_repository_artifact(
    repo_id: str,
    path: str = Query(..., min_length=1, description="Repository-relative POSIX path"),
    source: ArtifactRoot = Query(default="source", description="'source' or 'artifacts'"),
    start_line: Optional[int] = Query(default=None, ge=1),
    end_line: Optional[int] = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Serve an original repository file or derived artifact safely (Contract §5.3).

    - Path containment is enforced by `app.core.storage.safe_resolve` (400 `INVALID_PATH` on escape).
    - When `start_line` or `end_line` is specified, returns a JSON snippet (capped at 400 lines).
    - Otherwise returns raw bytes (real MIME for PNG/JPEG/WEBP/SVG/PDF; `text/plain; charset=utf-8`
      for everything else).
    - Always sets `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`.
    """
    repo = get_owned_repository(repo_id, current_user, db)
    target = safe_resolve(repo.repo_id, path, root=source)
    if not target.is_file():
        raise api_error(
            status.HTTP_404_NOT_FOUND,
            ErrorCode.NOT_FOUND,
            f"Artifact '{path}' was not found.",
        )

    # Line-range JSON snippet mode (used when clicking code/doc citations in the UI).
    if start_line is not None or end_line is not None:
        start = start_line or 1
        if end_line is not None and end_line < start:
            raise api_error(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                ErrorCode.VALIDATION_ERROR,
                "'end_line' must be greater than or equal to 'start_line'.",
            )
        text = target.read_bytes().decode("utf-8", errors="replace")
        lines = text.splitlines()
        total_lines = len(lines)

        requested_end = end_line if end_line is not None else start + MAX_ARTIFACT_LINES - 1
        # Enforce the hard 400-line ceiling per contract §5.3.
        capped_end = min(requested_end, start + MAX_ARTIFACT_LINES - 1)
        effective_end = min(capped_end, total_lines) if total_lines > 0 else start
        snippet_lines = lines[start - 1 : effective_end] if start <= total_lines else []

        return JSONResponse(
            content={
                "file_path": normalize_rel_path(path),
                "start_line": start,
                "end_line": effective_end,
                "total_lines": total_lines,
                "content": "\n".join(snippet_lines),
            },
            headers=ARTIFACT_SECURITY_HEADERS,
        )

    # Raw artifact delivery mode (used for images, PDFs, or full raw text view).
    ext = target.suffix.lower()
    media_type = ARTIFACT_MIME_MAP.get(ext, "text/plain; charset=utf-8")
    return Response(
        content=target.read_bytes(),
        media_type=media_type,
        headers=ARTIFACT_SECURITY_HEADERS,
    )
