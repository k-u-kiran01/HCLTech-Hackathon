"""
Repository file discovery, filtering, license detection, and manifest builder (Agent 1).

Produces `data/repos/{repo_id}/manifest.json` (`RepositoryManifest`), which is the
handoff contract consumed by Agent 2's preprocessing and indexing pipeline.

Design rules (contract §2 & Agent 1 Phase 3):
- Uses ONLY the shared helpers in `app.core.file_types` (`is_skipped_dir`,
  `is_secret_file`, `classify_file`, `looks_binary`, `BINARY_OK`) so Agent 1
  and Agent 2 always agree on file categories.
- Never follows symlinks (`os.walk(..., followlinks=False)` + `os.lstat`).
- Reads the first 8 KB once for classification + binary sniffing, then streams
  the remainder for SHA-256 hashing.
- Writes `manifest.json` atomically via `app.core.storage.write_json_atomic`.
"""

from __future__ import annotations

import hashlib
import os
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Optional

from app.config import settings
from app.core.file_types import (
    BINARY_OK,
    classify_file,
    is_secret_file,
    is_skipped_dir,
    looks_binary,
)
from app.core.storage import UnsafePathError, normalize_rel_path, write_json_atomic
from app.schemas.repository import (
    FileCategory,
    FileManifestEntry,
    InputType,
    RepositoryManifest,
)

HEAD_READ_BYTES = 8192
HASH_CHUNK_BYTES = 65536


def normalize_include_paths(include_paths: Optional[list[str]]) -> list[str]:
    """Normalize optional user-supplied `include_paths` into clean POSIX prefixes."""
    if not include_paths:
        return []
    normalized: list[str] = []
    for raw in include_paths:
        cleaned = raw.strip().strip("/")
        if not cleaned:
            continue
        rel = normalize_rel_path(cleaned)
        if rel and rel not in normalized:
            normalized.append(rel)
    return normalized


def _matches_include_paths(rel_path: str, prefixes: list[str]) -> bool:
    """
    Determine whether `rel_path` should be kept when `include_paths` is active.

    Always retains root `README*`, root `LICENSE*`/`COPYING*`, and files under `docs/`
    so high-level architecture docs and license info are never accidentally dropped.
    """
    if not prefixes:
        return True

    parts = PurePosixPath(rel_path).parts
    # Always keep root README*, LICENSE*, COPYING*, and anything under docs/
    if len(parts) == 1:
        upper_name = parts[0].upper()
        if upper_name.startswith(("README", "LICENSE", "COPYING")):
            return True
    if parts and parts[0].lower() == "docs":
        return True

    for prefix in prefixes:
        if rel_path == prefix or rel_path.startswith(prefix + "/"):
            return True
    return False


def detect_license_name(source_dir: Path) -> Optional[str]:
    """
    Inspect root `LICENSE*` / `COPYING*` files to detect a standard SPDX license ID.

    Returns:
        SPDX identifier (e.g. `"MIT"`, `"Apache-2.0"`), `"Unknown (see LICENSE)"`
        if a license file exists but is unrecognized, or `None` if no license file exists.
    """
    if not source_dir.is_dir():
        return None

    license_candidates: list[Path] = []
    for entry in sorted(source_dir.iterdir(), key=lambda p: p.name.lower()):
        try:
            st = os.lstat(entry)
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            continue
        upper = entry.name.upper()
        if upper.startswith("LICENSE") or upper.startswith("COPYING"):
            license_candidates.append(entry)

    if not license_candidates:
        return None

    for candidate in license_candidates:
        try:
            text = candidate.read_bytes()[:32768].decode("utf-8", errors="ignore")
        except OSError:
            continue
        spdx = _match_spdx_from_text(text)
        if spdx:
            return spdx

    return "Unknown (see LICENSE)"


def _match_spdx_from_text(text: str) -> Optional[str]:
    """Heuristic SPDX matcher covering common open-source licenses."""
    lower = text.lower()
    # Check AGPL / LGPL / GPL in specific-to-general order to avoid false positives.
    if "gnu affero general public license" in lower and ("version 3" in lower or "agpl-3" in lower):
        return "AGPL-3.0"
    if "gnu lesser general public license" in lower or "gnu library general public license" in lower:
        if "version 3" in lower:
            return "LGPL-3.0"
        if "version 2.1" in lower:
            return "LGPL-2.1"
        return "LGPL"
    if "gnu general public license" in lower:
        if "version 3" in lower:
            return "GPL-3.0"
        if "version 2" in lower:
            return "GPL-2.0"
    if "apache license" in lower and ("version 2.0" in lower or "apache-2.0" in lower):
        return "Apache-2.0"
    if "mozilla public license" in lower and "2.0" in lower:
        return "MPL-2.0"
    if "permission is hereby granted, free of charge" in lower or "the mit license" in lower:
        return "MIT"
    if "redistribution and use in source and binary forms" in lower:
        if "neither the name of" in lower:
            return "BSD-3-Clause"
        return "BSD-2-Clause"
    return None


def _read_head_and_sha256(path: Path) -> tuple[bytes, str]:
    """Read the first 8 KB for classification/binary checks and stream-hash the entire file."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        head = fh.read(HEAD_READ_BYTES)
        hasher.update(head)
        while True:
            chunk = fh.read(HASH_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)
    return head, hasher.hexdigest()


def build_manifest(
    *,
    repo_id: str,
    owner_user_id: str,
    name: str,
    input_type: InputType,
    source_dir: Path,
    source_url: Optional[str] = None,
    branch: Optional[str] = None,
    commit_sha: Optional[str] = None,
    include_paths: Optional[list[str]] = None,
) -> RepositoryManifest:
    """
    Walk `source_dir` safely, filter & classify files, write `manifest.json`
    atomically, and return the resulting `RepositoryManifest`.
    """
    max_file_bytes = settings.max_file_size_mb * 1024 * 1024
    normalized_prefixes = normalize_include_paths(include_paths)

    files: list[FileManifestEntry] = []
    category_counts: dict[str, int] = {}
    total_discovered = 0
    filtered_out = 0

    for current_root, dirs, filenames in os.walk(source_dir, topdown=True, followlinks=False):
        root_path = Path(current_root)

        # Prune skipped directories and symlinked directories in-place so os.walk
        # never descends into `node_modules`, `.git`, `.venv`, or symlink escapes.
        kept_dirs: list[str] = []
        for dname in sorted(dirs):
            if is_skipped_dir(dname):
                continue
            dpath = root_path / dname
            try:
                dst = os.lstat(dpath)
            except OSError:
                continue
            if stat.S_ISLNK(dst.st_mode):
                continue
            kept_dirs.append(dname)
        dirs[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = root_path / fname
            try:
                fst = os.lstat(fpath)
            except OSError:
                continue

            # Never index symlinks or special files (FIFOs, sockets, devices).
            if stat.S_ISLNK(fst.st_mode) or not stat.S_ISREG(fst.st_mode):
                continue

            try:
                raw_rel = fpath.relative_to(source_dir).as_posix()
                rel_path = normalize_rel_path(raw_rel)
            except (ValueError, UnsafePathError):
                continue

            total_discovered += 1

            # 1. Exclude secret-like files (`.env`, `*.pem`, `*.key`, credentials, etc.).
            if is_secret_file(rel_path):
                filtered_out += 1
                continue

            # 2. Apply optional `include_paths` scope filter.
            if not _matches_include_paths(rel_path, normalized_prefixes):
                filtered_out += 1
                continue

            # 3. Skip oversized files.
            if fst.st_size > max_file_bytes:
                filtered_out += 1
                continue

            # 4. Read head once + compute SHA-256.
            try:
                head, digest = _read_head_and_sha256(fpath)
            except OSError:
                filtered_out += 1
                continue

            # 5. Classify via shared contract helper.
            category, language = classify_file(rel_path, head)

            # 6. Skip unsupported or unexpected binary files (allow IMAGE / PDF binaries).
            if category == FileCategory.UNSUPPORTED:
                filtered_out += 1
                continue
            if looks_binary(head) and category not in BINARY_OK:
                filtered_out += 1
                continue

            ext = PurePosixPath(rel_path).suffix.lower()
            files.append(
                FileManifestEntry(
                    relative_path=rel_path,
                    category=category,
                    language=language,
                    size_bytes=fst.st_size,
                    sha256=digest,
                    extension=ext,
                )
            )
            category_counts[category.value] = category_counts.get(category.value, 0) + 1

    # Deterministic ordering helps reproducible evaluation and diffing.
    files.sort(key=lambda item: item.relative_path)

    license_name = detect_license_name(source_dir)
    manifest = RepositoryManifest(
        repo_id=repo_id,
        owner_user_id=owner_user_id,
        name=name,
        input_type=input_type,
        source_url=source_url,
        branch=branch,
        commit_sha=commit_sha,
        license_name=license_name,
        include_paths=normalized_prefixes,
        created_at=datetime.now(timezone.utc),
        total_files_discovered=total_discovered,
        total_files_included=len(files),
        filtered_out_count=filtered_out,
        category_counts=category_counts,
        files=files,
    )

    # Atomically persist manifest.json so Agent 2 never reads a partial file.
    write_json_atomic(
        settings.repo_manifest_path(repo_id),
        manifest.model_dump(mode="json"),
    )
    return manifest
