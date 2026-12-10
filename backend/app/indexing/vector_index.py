"""
Agent 2 — Exact-cosine Numpy Vector Index builder (Partition 3).

Embeds `EvidenceObject`s via `gemini_client.embed_texts(..., task_type="RETRIEVAL_DOCUMENT")`
and atomically writes:
  - `indexes/embeddings.npy`     (float32 (N, dim), L2-normalized)
  - `indexes/embedding_ids.json` (list[str] evidence_id; row i <-> embedding_ids[i])
  - `indexes/index_meta.json`    (IndexMeta matching current embedding model & dim)

If evidence count exceeds `settings.max_embedding_chunks`, embeds in modality priority order
(`code, image, api_spec, sql_schema, documentation, pdf, log, test_report, config`) and sets
`IndexMeta.embedding_truncated = True`.

On `GeminiUnavailableError` or `GeminiCallError`: writes NO vector files, removes any stale
vector files from prior runs, sets `ready=False`, and returns a clear limitation so ingestion
degrades cleanly to `PARTIAL_READY` (BM25 + graph).
"""

from __future__ import annotations

import logging
import math
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from app.config import settings
from app.core.gemini_client import GeminiCallError, GeminiUnavailableError, gemini_client
from app.core.storage import (
    EMBEDDING_IDS_FILE,
    EMBEDDINGS_FILE,
    INDEX_META_FILE,
    write_json_atomic,
)
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.repository import IndexMeta

logger = logging.getLogger(__name__)

_MODALITY_PRIORITY: dict[Modality, int] = {
    Modality.CODE: 0,
    Modality.IMAGE: 1,
    Modality.API_SPEC: 2,
    Modality.SQL_SCHEMA: 3,
    Modality.DOCUMENTATION: 4,
    Modality.PDF: 5,
    Modality.LOG: 6,
    Modality.TEST_REPORT: 7,
    Modality.CONFIG: 8,
    Modality.FINDING: 9,
}


@dataclass
class VectorIndexResult:
    ready: bool = False
    embedded_count: int = 0
    truncated: bool = False
    degraded: bool = False
    limitations: list[str] = field(default_factory=list)
    gemini_calls: int = 0
    meta: Optional[IndexMeta] = None


def build_embedding_text(ev: EvidenceObject) -> str:
    """Canonical text representation embedded for each EvidenceObject."""
    symbols_str = ", ".join(ev.symbol_names)
    return f"{ev.modality.value} | {ev.file_path} | {symbols_str}\n{ev.summary or ''}\n{ev.content}"


def _select_for_embedding(objs: list[EvidenceObject]) -> tuple[list[EvidenceObject], bool]:
    """Return `(selected, truncated)` respecting `settings.max_embedding_chunks` priority order."""
    cap = settings.max_embedding_chunks
    if len(objs) <= cap:
        return list(objs), False
    ordered = sorted(
        enumerate(objs),
        key=lambda pair: (_MODALITY_PRIORITY.get(pair[1].modality, 99), pair[0]),
    )
    return [obj for _, obj in ordered[:cap]], True


def _write_npy_atomic(path: Path, matrix: np.ndarray) -> None:
    """Atomically save a numpy array to `path` via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            np.save(fh, matrix)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _remove_vector_files(repo_id: str) -> None:
    for fname in (EMBEDDINGS_FILE, EMBEDDING_IDS_FILE, INDEX_META_FILE):
        p = settings.repo_index_file(repo_id, fname)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass


def build_vector_index(repo_id: str, evidence: list[EvidenceObject]) -> VectorIndexResult:
    """
    Build and persist the numpy cosine vector index for `repo_id`.
    Never raises on Gemini unavailability/call errors; degrades cleanly instead.
    """
    result = VectorIndexResult()
    if not evidence:
        _remove_vector_files(repo_id)
        result.limitations.append("Vector index unavailable: no evidence objects to embed.")
        result.degraded = True
        return result

    selected, truncated = _select_for_embedding(evidence)
    texts = [build_embedding_text(ev) for ev in selected]
    ids = [ev.evidence_id for ev in selected]

    try:
        matrix = gemini_client.embed_texts(texts, task_type="RETRIEVAL_DOCUMENT")
    except (GeminiUnavailableError, GeminiCallError) as exc:
        logger.warning("Vector index build degraded for repo %s: %s", repo_id, exc)
        _remove_vector_files(repo_id)
        result.ready = False
        result.degraded = True
        result.limitations.append(f"Vector index unavailable: {exc}")
        return result

    if matrix.shape != (len(ids), settings.gemini_embedding_dim):
        _remove_vector_files(repo_id)
        result.ready = False
        result.degraded = True
        result.limitations.append(
            f"Vector index unavailable: unexpected embedding shape {matrix.shape} "
            f"(expected {(len(ids), settings.gemini_embedding_dim)})."
        )
        return result

    matrix = np.asarray(matrix, dtype=np.float32)

    meta = IndexMeta(
        repo_id=repo_id,
        embedding_model=settings.gemini_embedding_model,
        embedding_dim=settings.gemini_embedding_dim,
        embedded_count=len(ids),
        total_evidence=len(evidence),
        embedding_truncated=truncated,
        built_at=datetime.now(timezone.utc),
    )

    # Atomic writes: embeddings.npy, embedding_ids.json, then index_meta.json last (cache-invalidation marker)
    _write_npy_atomic(settings.repo_index_file(repo_id, EMBEDDINGS_FILE), matrix)
    write_json_atomic(settings.repo_index_file(repo_id, EMBEDDING_IDS_FILE), ids)
    write_json_atomic(settings.repo_index_file(repo_id, INDEX_META_FILE), meta.model_dump(mode="json"))

    result.ready = True
    result.embedded_count = len(ids)
    result.truncated = truncated
    result.degraded = False
    result.meta = meta
    result.gemini_calls = math.ceil(len(texts) / max(1, settings.gemini_embedding_batch_size))
    if truncated:
        result.limitations.append(
            f"Vector embeddings capped at {settings.max_embedding_chunks} of {len(evidence)} evidence chunks "
            f"(BM25 still covers all {len(evidence)} chunks)."
        )
    return result
