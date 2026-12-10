"""
SHARED CONTRACT (owner: Integration Lead) — path safety, stable IDs and index file names.

Used by Agent 1 (artifact endpoint), Agent 2 (index writers) and Agent 3 (read-only tools)
so path containment and ID formats have exactly one implementation.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Optional

from app.config import settings

ArtifactRoot = Literal["source", "artifacts"]

# Canonical index files inside settings.repo_indexes_dir(repo_id). Agent 2 writes, Agent 3 reads.
EVIDENCE_FILE = "evidence.json"            # list[EvidenceObject]
EMBEDDINGS_FILE = "embeddings.npy"         # float32 (N, dim), L2-normalized, row i <-> EMBEDDING_IDS_FILE[i]
EMBEDDING_IDS_FILE = "embedding_ids.json"  # list[str] evidence_id
INDEX_META_FILE = "index_meta.json"        # IndexMeta (embedding model/dim must match query-time settings)
GRAPH_FILE = "graph.json"                  # CodeGraphData
LINKS_FILE = "cross_modal_links.json"      # list[CrossModalLink]
INDEX_FILES = (EVIDENCE_FILE, EMBEDDINGS_FILE, EMBEDDING_IDS_FILE, INDEX_META_FILE, GRAPH_FILE, LINKS_FILE)


class UnsafePathError(ValueError):
    """Raised when a requested path escapes the repository sandbox."""


def normalize_rel_path(rel_path: str) -> str:
    """Return a POSIX relative path or raise UnsafePathError (no absolute paths, drives, or '..')."""
    candidate = (rel_path or "").replace("\\", "/").strip()
    if not candidate or candidate.startswith("/") or (len(candidate) > 1 and candidate[1] == ":"):
        raise UnsafePathError(f"Path must be repository-relative: {rel_path!r}")
    parts = PurePosixPath(candidate).parts
    if any(part in ("..", "") for part in parts):
        raise UnsafePathError(f"Path traversal rejected: {rel_path!r}")
    return "/".join(p for p in parts if p != ".")


def safe_resolve(repo_id: str, rel_path: str, root: ArtifactRoot = "source") -> Path:
    """
    Resolve `rel_path` inside the repo's source/ or artifacts/ directory.
    Follows symlinks THEN checks containment, so symlink escapes are rejected too.
    """
    base = (settings.repo_source_dir(repo_id) if root == "source" else settings.repo_artifacts_dir(repo_id)).resolve()
    target = (base / normalize_rel_path(rel_path)).resolve()
    if not target.is_relative_to(base):
        raise UnsafePathError(f"Path escapes repository sandbox: {rel_path!r}")
    return target


def make_evidence_id(file_path: str, start_line: Optional[int] = None, end_line: Optional[int] = None,
                     page_number: Optional[int] = None, part: int = 0, kind: str = "chunk") -> str:
    """Stable evidence ID: identical inputs give identical IDs across re-ingestion (keeps eval comparable)."""
    key = f"{kind}|{file_path}|{start_line}|{end_line}|{page_number}|{part}"
    return "ev_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def make_symbol_id(file_path: str, qualified_name: str) -> str:
    """Symbol ID format: `<posix file path>::<qualified name>`, e.g. `app/auth.py::AuthService.login`."""
    return f"{file_path}::{qualified_name}"


def make_link_id(source_id: str, target_id: str, relation_type: str) -> str:
    return "lnk_" + hashlib.sha1(f"{source_id}|{target_id}|{relation_type}".encode("utf-8")).hexdigest()[:16]


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON via temp file + os.replace so readers never observe half-written files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, default=str)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)
