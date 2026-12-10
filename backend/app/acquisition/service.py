"""
Repository acquisition orchestrator service (Agent 1 — Partition 1).

Coordinates GitHub cloning or ZIP extraction followed by manifest construction,
ensuring any partial repository directory is cleaned up if acquisition fails.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from app.acquisition.github_cloner import clone_github_repo, safe_rmtree
from app.acquisition.manifest import build_manifest
from app.acquisition.zip_extractor import extract_zip_archive
from app.config import settings
from app.schemas.repository import InputType, RepositoryManifest

logger = logging.getLogger(__name__)


def acquire(
    *,
    repo_id: str,
    owner_user_id: str,
    name: str,
    input_type: InputType,
    source_url: Optional[str] = None,
    branch: Optional[str] = None,
    zip_path: Optional[Path] = None,
    include_paths: Optional[list[str]] = None,
) -> RepositoryManifest:
    """
    Acquire a repository into `data/repos/{repo_id}/source/` and write `manifest.json`.

    On any error, removes the partial repository directory before re-raising so
    no half-extracted files are left behind on disk.
    """
    repo_dir = settings.repo_dir(repo_id)
    source_dir = settings.repo_source_dir(repo_id)
    commit_sha: Optional[str] = None
    resolved_branch: Optional[str] = branch

    try:
        # Start from a clean directory layout for this repository.
        repo_dir.mkdir(parents=True, exist_ok=True)
        settings.repo_artifacts_dir(repo_id).mkdir(parents=True, exist_ok=True)
        settings.repo_indexes_dir(repo_id).mkdir(parents=True, exist_ok=True)

        if input_type == InputType.GITHUB_URL:
            if not source_url:
                raise ValueError("source_url is required for github_url acquisition.")
            commit_sha, resolved_branch = clone_github_repo(
                url=source_url,
                dest=source_dir,
                branch=branch,
            )
        elif input_type == InputType.ZIP_UPLOAD:
            if zip_path is None or not zip_path.is_file():
                raise ValueError("Uploaded ZIP file is missing for zip_upload acquisition.")
            extract_zip_archive(zip_path=zip_path, dest=source_dir)
        else:
            raise ValueError(f"Unsupported input_type: {input_type}")

        return build_manifest(
            repo_id=repo_id,
            owner_user_id=owner_user_id,
            name=name,
            input_type=input_type,
            source_dir=source_dir,
            source_url=source_url,
            branch=resolved_branch,
            commit_sha=commit_sha,
            include_paths=include_paths,
        )
    except Exception:
        logger.exception("Repository acquisition failed for repo_id=%s; cleaning up.", repo_id)
        safe_rmtree(repo_dir)
        raise
    finally:
        # Remove the temporary uploaded ZIP file once extraction finishes or fails.
        if zip_path is not None and zip_path.exists():
            zip_path.unlink(missing_ok=True)
