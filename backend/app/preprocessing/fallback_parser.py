"""
Agent 2 — Fallback deterministic text parser.

Used when a primary parser raises an exception or encounters malformed input.
Decodes bytes with chardet (errors='replace'), emits fixed-window line chunks,
and always records a FailedFileRecord(fallback_applied=True) when invoked after a primary failure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.config import settings
from app.core.storage import make_evidence_id, normalize_rel_path
from app.preprocessing import (
    ParsedFile,
    category_to_modality,
    is_test_code_file,
    read_text_safe,
    split_lines_with_overlap,
)
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.repository import FailedFileRecord, FileCategory, FileManifestEntry


def parse_fallback_file(
    repo_id: str,
    entry: FileManifestEntry,
    abs_path: Path,
    *,
    reason: Optional[str] = None,
    stage: str = "parsing",
) -> ParsedFile:
    """Decode text with chardet fallback and emit fixed-window line chunks."""
    rel_path = normalize_rel_path(entry.relative_path)
    result = ParsedFile()

    if reason:
        result.failures.append(
            FailedFileRecord(
                relative_path=rel_path,
                category=entry.category,
                stage=stage,
                reason=reason,
                fallback_applied=True,
            )
        )

    try:
        text, _ = read_text_safe(abs_path)
    except Exception as exc:  # noqa: BLE001
        result.failures.append(
            FailedFileRecord(
                relative_path=rel_path,
                category=entry.category,
                stage=stage,
                reason=f"Fallback read failed: {exc}",
                fallback_applied=False,
            )
        )
        return result

    if not text.strip():
        return result

    lines = text.splitlines()
    modality = category_to_modality(entry.category)
    metadata: dict[str, object] = {"fallback_parser": True}
    if modality == Modality.CODE and is_test_code_file(rel_path):
        metadata["is_test"] = True

    windows = split_lines_with_overlap(
        lines,
        start_line=1,
        max_chars=settings.chunk_max_chars,
        overlap_chars=settings.chunk_overlap_chars,
    )
    for part_idx, (s_line, e_line, content) in enumerate(windows):
        ev_id = make_evidence_id(rel_path, s_line, e_line, None, part_idx, "fallback")
        result.evidence.append(
            EvidenceObject(
                evidence_id=ev_id,
                repo_id=repo_id,
                modality=modality,
                file_path=rel_path,
                content=content,
                summary=f"{rel_path} (lines {s_line}-{e_line}, fallback)",
                start_line=s_line,
                end_line=e_line,
                language=entry.language,
                metadata=dict(metadata),
            )
        )

    return result
