"""
Agent 2 — Canonical Evidence Store writer/reader (Partition 3).

Writes `indexes/evidence.json` atomically using `app.core.storage.write_json_atomic`.
BM25 is NOT persisted (Agent 3 builds BM25Okapi in memory from `evidence.json` using `code_tokenize`).
"""

from __future__ import annotations

from pathlib import Path

from app.config import settings
from app.core.storage import EVIDENCE_FILE, read_json, write_json_atomic
from app.schemas.evidence import EvidenceObject


def deduplicate_evidence(objs: list[EvidenceObject]) -> list[EvidenceObject]:
    """Deduplicate evidence objects by `evidence_id`, preserving first occurrence order."""
    seen: set[str] = set()
    unique: list[EvidenceObject] = []
    for obj in objs:
        if obj.evidence_id not in seen:
            seen.add(obj.evidence_id)
            unique.append(obj)
    return unique


def save_evidence(repo_id: str, objs: list[EvidenceObject]) -> Path:
    """Atomically persist `list[EvidenceObject]` into `indexes/evidence.json`."""
    unique = deduplicate_evidence(objs)
    out_path = settings.repo_index_file(repo_id, EVIDENCE_FILE)
    payload = [obj.model_dump(mode="json") for obj in unique]
    write_json_atomic(out_path, payload)
    return out_path


def load_evidence(repo_id: str) -> list[EvidenceObject]:
    """Load persisted `EvidenceObject` list from `indexes/evidence.json`."""
    path = settings.repo_index_file(repo_id, EVIDENCE_FILE)
    raw = read_json(path, default=[]) or []
    return [EvidenceObject.model_validate(item) for item in raw]
