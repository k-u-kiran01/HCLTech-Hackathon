"""
Safe GitHub HTTPS repository cloner (Agent 1 — Partition 1).

Security defenses:
1. Strict URL allowlist regex: only `https://github.com/<owner>/<repo>[.git][/]`
   is permitted. Rejects embedded credentials (`user:pass@`), query strings,
   fragments, SSH (`git@`), `file://`, and non-GitHub hosts.
2. Safe subprocess execution: `shell=False`, `core.symlinks=false`, empty
   `credential.helper`, `GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never`, and
   a hard timeout (`settings.git_clone_timeout_seconds`) so private/missing
   repos fail fast instead of hanging on a credential prompt.
3. Deletes `.git/` after recording `HEAD` commit SHA and branch name so git
   metadata/objects are never indexed or exposed as artifacts.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Optional

from app.api.errors import api_error
from app.config import settings
from app.schemas.rag import ErrorCode

# Strict allowlist pattern matching contract §7 and Agent 1 Phase 3.
GITHUB_URL_PATTERN = re.compile(
    r"^https://github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(\.git)?/?$"
)

# Restrict branch names so flag injection (e.g. "--upload-pack=...") is impossible.
BRANCH_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_./-]+$")


class GitCloneError(RuntimeError):
    """Raised when `git clone` fails or times out during background acquisition."""


def _remove_readonly(func, path, _exc_info) -> None:
    """
    Windows-compatible error handler for `shutil.rmtree`.
    Git pack/index files inside `.git/` are marked read-only on Windows; clearing
    the read-only bit allows clean deletion.
    """
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def safe_rmtree(path: Path) -> None:
    """Recursively remove a directory tree if it exists (Windows read-only safe)."""
    if path.exists():
        shutil.rmtree(path, onerror=_remove_readonly)


def validate_github_url(url: str, branch: Optional[str] = None) -> tuple[str, str]:
    """
    Validate a public GitHub HTTPS URL (and optional branch name).

    Returns:
        `(clean_url, derived_repo_name)`

    Raises:
        HTTP 400 `INVALID_GITHUB_URL` if the URL or branch name violates policy.
    """
    cleaned = (url or "").strip()
    match = GITHUB_URL_PATTERN.match(cleaned)
    if not match:
        raise api_error(
            400,
            ErrorCode.INVALID_GITHUB_URL,
            "Only public HTTPS GitHub URLs of the form https://github.com/<owner>/<repo> are allowed.",
        )

    owner = match.group("owner")
    repo = match.group("repo")
    # Guard against degenerate path segments like "." or ".."
    if owner in {".", ".."} or repo in {".", ".."}:
        raise api_error(
            400,
            ErrorCode.INVALID_GITHUB_URL,
            "Invalid GitHub repository owner or name.",
        )

    if branch is not None and branch.strip():
        clean_branch = branch.strip()
        if clean_branch.startswith("-") or ".." in clean_branch or not BRANCH_NAME_PATTERN.match(clean_branch):
            raise api_error(
                400,
                ErrorCode.INVALID_GITHUB_URL,
                "Invalid branch name supplied.",
            )

    return cleaned, repo


def clone_github_repo(
    url: str,
    dest: Path,
    branch: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """
    Shallow-clone a validated GitHub HTTPS repository into `dest`.

    Returns:
        `(commit_sha, resolved_branch)`

    Raises:
        GitCloneError on non-zero git exit status, timeout, or missing git binary.
    """
    clean_url, _ = validate_github_url(url, branch=branch)
    clean_branch = branch.strip() if branch and branch.strip() else None

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        safe_rmtree(dest)

    # Build the git clone command with symlinks disabled and credential prompts off.
    cmd = [
        "git",
        "-c",
        "core.symlinks=false",
        "-c",
        "credential.helper=",
        "clone",
        "--depth",
        "1",
        "--no-tags",
    ]
    if clean_branch:
        cmd.extend(["--branch", clean_branch])
    cmd.extend([clean_url, str(dest)])

    # Non-interactive environment prevents Git Credential Manager pop-ups on Windows/macOS.
    git_env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
    }

    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            capture_output=True,
            text=True,
            timeout=settings.git_clone_timeout_seconds,
            env=git_env,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitCloneError(
            f"Git clone timed out after {settings.git_clone_timeout_seconds} seconds."
        ) from exc
    except FileNotFoundError as exc:
        raise GitCloneError("Git executable was not found on the server PATH.") from exc

    if proc.returncode != 0:
        stderr = (proc.stderr or proc.stdout or "").strip()
        # Keep the message clear and concise without dumping environment details.
        first_line = stderr.splitlines()[-1] if stderr else "Unknown git clone error."
        raise GitCloneError(f"Failed to clone GitHub repository: {first_line}")

    # Record exact commit SHA and checked-out branch before deleting `.git/`.
    commit_sha = _run_git_rev_parse(dest, ["rev-parse", "HEAD"], git_env)
    resolved_branch = _run_git_rev_parse(dest, ["rev-parse", "--abbrev-ref", "HEAD"], git_env)
    if resolved_branch == "HEAD" and clean_branch:
        resolved_branch = clean_branch

    # Remove `.git/` so internal git packfiles are never scanned or exposed.
    safe_rmtree(dest / ".git")

    return commit_sha, resolved_branch or clean_branch


def _run_git_rev_parse(repo_dir: Path, args: list[str], git_env: dict[str, str]) -> Optional[str]:
    """Run a lightweight read-only `git rev-parse` helper inside the cloned directory."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            shell=False,
            capture_output=True,
            text=True,
            timeout=15,
            env=git_env,
        )
        if res.returncode == 0:
            value = res.stdout.strip()
            return value or None
    except Exception:  # noqa: BLE001
        return None
    return None
