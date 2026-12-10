"""
Agent 2 — Multimodal Preprocessing Package (Partition 2).

Shared dataclasses and deterministic helpers used across all parsers:
  - `ParsedFile`: uniform output container returned by every parser.
  - `VisualCandidate`: raster image or rendered PDF page queued for visual parsing.
  - `category_to_modality`: canonical FileCategory -> Modality mapping.
  - `split_lines_with_overlap`: line-accurate chunk splitter with overlap.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Optional

import chardet

from app.core.storage import ArtifactRoot
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.graph import GraphEdge, SymbolEntry
from app.schemas.repository import FailedFileRecord, FileCategory

_CATEGORY_TO_MODALITY: dict[FileCategory, Modality] = {
    FileCategory.SOURCE_CODE: Modality.CODE,
    FileCategory.DOCUMENTATION: Modality.DOCUMENTATION,
    FileCategory.CONFIG: Modality.CONFIG,
    FileCategory.PDF: Modality.PDF,
    FileCategory.IMAGE: Modality.IMAGE,
    FileCategory.LOG: Modality.LOG,
    FileCategory.TEST_REPORT: Modality.TEST_REPORT,
    FileCategory.API_SPEC: Modality.API_SPEC,
    FileCategory.SQL_SCHEMA: Modality.SQL_SCHEMA,
}

_TEST_FILE_PATTERNS = (
    re.compile(r"^test_.*\.py$", re.I),
    re.compile(r".*_test\.py$", re.I),
    re.compile(r".*_test\.go$", re.I),
    re.compile(r".*\.(spec|test)\.(ts|tsx|js|jsx|mjs)$", re.I),
    re.compile(r".*Tests?\.(java|kt|cs)$"),
    re.compile(r".*_spec\.rb$", re.I),
)


@dataclass
class VisualCandidate:
    """An image file or rendered PDF page queued for Phase 2 visual parsing."""

    file_path: str  # Original repo-relative POSIX path (image or PDF)
    artifact_ref: str  # POSIX path relative to artifact_root
    artifact_root: ArtifactRoot = "source"
    page_number: Optional[int] = None
    source_category: FileCategory = FileCategory.IMAGE


@dataclass
class ParsedFile:
    """Uniform return type of every deterministic or visual parser."""

    evidence: list[EvidenceObject] = field(default_factory=list)
    symbols: list[SymbolEntry] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    failures: list[FailedFileRecord] = field(default_factory=list)
    visual_candidates: list[VisualCandidate] = field(default_factory=list)


def category_to_modality(category: FileCategory) -> Modality:
    """Map FileCategory to its canonical EvidenceObject Modality."""
    return _CATEGORY_TO_MODALITY.get(category, Modality.DOCUMENTATION)


def is_test_code_file(rel_path: str) -> bool:
    """Return True if a source code file is a test file (stays Modality.CODE with metadata['is_test']=True)."""
    p = PurePosixPath(rel_path)
    name = p.name
    if any(pat.match(name) for pat in _TEST_FILE_PATTERNS):
        return True
    lower_parts = {part.lower() for part in p.parts[:-1]}
    return bool(lower_parts & {"tests", "test", "__tests__", "spec", "specs"})


def read_text_safe(abs_path: Path) -> tuple[str, bool]:
    """
    Read a text file without following symlinks.
    Tries UTF-8 first, then falls back to chardet with errors='replace'.
    Returns (decoded_text, used_chardet_fallback).
    """
    if abs_path.is_symlink():
        raise ValueError(f"Refusing to follow symlink: {abs_path.name}")
    raw = abs_path.read_bytes()
    try:
        return raw.decode("utf-8"), False
    except UnicodeDecodeError:
        detected = chardet.detect(raw[:65536])
        enc = detected.get("encoding") or "latin-1"
        try:
            return raw.decode(enc, errors="replace"), True
        except LookupError:
            return raw.decode("utf-8", errors="replace"), True


def split_lines_with_overlap(
    lines: list[str],
    start_line: int,
    max_chars: int,
    overlap_chars: int,
) -> list[tuple[int, int, str]]:
    """
    Split `lines` (whose first element corresponds to 1-indexed `start_line`) into chunks
    of at most `max_chars` characters on line boundaries, keeping `overlap_chars` of
    trailing context between consecutive parts.

    Always makes forward progress and preserves exact 1-based `(chunk_start, chunk_end)` line numbers.
    """
    if not lines:
        return []

    max_chars = max(200, max_chars)
    overlap_chars = max(0, min(overlap_chars, max_chars // 2))

    full_text = "\n".join(lines)
    if len(full_text) <= max_chars:
        return [(start_line, start_line + len(lines) - 1, full_text)]

    chunks: list[tuple[int, int, str]] = []
    n = len(lines)
    idx = 0

    while idx < n:
        cur_chars = 0
        end = idx
        while end < n:
            line_len = len(lines[end]) + (1 if end > idx else 0)
            if end > idx and cur_chars + line_len > max_chars:
                break
            cur_chars += line_len
            end += 1

        chunk_lines = lines[idx:end]
        chunk_text = "\n".join(chunk_lines)
        # Guard against a single ultra-long line (e.g. minified bundle)
        if len(chunk_lines) == 1 and len(chunk_text) > max_chars:
            chunk_text = chunk_text[:max_chars]

        chunks.append((start_line + idx, start_line + end - 1, chunk_text))

        if end >= n:
            break

        # Walk backwards from `end` to gather up to `overlap_chars` of overlap lines
        overlap_acc = 0
        next_idx = end
        while next_idx > idx + 1:
            candidate_len = len(lines[next_idx - 1]) + 1
            if overlap_acc + candidate_len > overlap_chars:
                break
            overlap_acc += candidate_len
            next_idx -= 1

        # Guarantee strictly forward progress
        if next_idx <= idx:
            next_idx = idx + 1
        idx = next_idx

    return chunks
