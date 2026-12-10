"""
Vector, BM25, and Hybrid (RRF) search over a RepoIndexBundle (Agent 3, Phase 1).

Reused by the orchestrator's deterministic pre-retrieval, by the read-only search tools,
and by the evaluation baselines (vector_only, hybrid_rag).
"""

from __future__ import annotations

import logging
from typing import Optional

import numpy as np

from app.config import settings
from app.core.gemini_client import GeminiCallError, gemini_client
from app.core.text import code_tokenize
from app.retrieval.repo_loader import RepoIndexBundle
from app.schemas.evidence import EvidenceObject, Modality

logger = logging.getLogger(__name__)


def vector_search(
    bundle: RepoIndexBundle,
    query: str,
    k: Optional[int] = None,
    modality: Optional[Modality] = None,
) -> list[tuple[EvidenceObject, float]]:
    """
    Exact cosine similarity search over L2-normalized embeddings.
    Lets `GeminiUnavailableError` and `GeminiCallError` propagate so callers can
    either report tool errors or degrade gracefully to BM25.
    """
    top_k = k if k is not None else settings.retrieval_top_k_vector
    if top_k <= 0 or not query or not query.strip():
        return []
    if bundle.embeddings is None or not bundle.embedding_ids:
        return []

    query_mat = gemini_client.embed_texts([query.strip()], task_type="RETRIEVAL_QUERY")
    if query_mat.shape[0] == 0:
        return []
    query_vec = query_mat[0]

    scores = bundle.embeddings @ query_vec
    if scores.size == 0:
        return []

    # Sort descending by score
    order = np.argsort(-scores)
    results: list[tuple[EvidenceObject, float]] = []
    for idx in order:
        eid = bundle.embedding_ids[int(idx)]
        ev = bundle.evidence.get(eid)
        if ev is None:
            continue
        if modality is not None and ev.modality != modality:
            continue
        results.append((ev, float(scores[int(idx)])))
        if len(results) >= top_k:
            break
    return results


def bm25_search(
    bundle: RepoIndexBundle,
    query: str,
    k: Optional[int] = None,
    modality: Optional[Modality] = None,
) -> list[tuple[EvidenceObject, float]]:
    """BM25Okapi lexical search using `app.core.text.code_tokenize`."""
    top_k = k if k is not None else settings.retrieval_top_k_bm25
    if top_k <= 0 or not query or not query.strip():
        return []
    if bundle.bm25 is None or not bundle.evidence_ids:
        return []

    tokens = code_tokenize(query)
    if not tokens:
        return []

    scores = bundle.bm25.get_scores(tokens)
    scored_indices = [
        (float(score), idx)
        for idx, score in enumerate(scores)
        if score > 0.0
    ]
    if not scored_indices:
        return []

    scored_indices.sort(key=lambda pair: (-pair[0], pair[1]))
    results: list[tuple[EvidenceObject, float]] = []
    for score, idx in scored_indices:
        eid = bundle.evidence_ids[idx]
        ev = bundle.evidence.get(eid)
        if ev is None:
            continue
        if modality is not None and ev.modality != modality:
            continue
        results.append((ev, score))
        if len(results) >= top_k:
            break
    return results


def _rrf_combine(
    ranked_lists: list[list[tuple[EvidenceObject, float]]],
    rrf_k: int,
    top_k: int,
) -> list[tuple[EvidenceObject, float]]:
    scores: dict[str, float] = {}
    objects: dict[str, EvidenceObject] = {}
    for ranked in ranked_lists:
        for rank, (ev, _raw_score) in enumerate(ranked, start=1):
            objects[ev.evidence_id] = ev
            scores[ev.evidence_id] = scores.get(ev.evidence_id, 0.0) + (1.0 / (rrf_k + rank))

    merged = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
    return [(objects[eid], score) for eid, score in merged[:top_k]]


def hybrid_search(
    bundle: RepoIndexBundle,
    query: str,
    k: Optional[int] = None,
    modality: Optional[Modality] = None,
    limitations_out: Optional[list[str]] = None,
) -> list[tuple[EvidenceObject, float]]:
    """
    Reciprocal Rank Fusion (RRF) of vector search and BM25 search.
    Degrades cleanly to BM25-only if embeddings are unavailable or `GeminiCallError` occurs.
    Lets `GeminiUnavailableError` propagate when embeddings are configured and active.
    """
    top_k = k if k is not None else settings.retrieval_final_top_k
    if top_k <= 0 or not query or not query.strip():
        return []

    bm25_k = max(top_k, settings.retrieval_top_k_bm25)
    vec_k = max(top_k, settings.retrieval_top_k_vector)

    bm25_hits = bm25_search(bundle, query, k=bm25_k, modality=modality)

    vec_hits: list[tuple[EvidenceObject, float]] = []
    if bundle.vector_enabled:
        try:
            vec_hits = vector_search(bundle, query, k=vec_k, modality=modality)
        except GeminiCallError as exc:
            msg = f"Vector search failed during hybrid retrieval ({exc}); fell back to BM25."
            logger.warning(msg)
            if limitations_out is not None and msg not in limitations_out:
                limitations_out.append(msg)

    lists_to_fuse = [lst for lst in (vec_hits, bm25_hits) if lst]
    if not lists_to_fuse:
        return []

    return _rrf_combine(lists_to_fuse, rrf_k=settings.retrieval_rrf_k, top_k=top_k)
