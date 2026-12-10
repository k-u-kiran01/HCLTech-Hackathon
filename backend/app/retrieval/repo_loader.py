"""
Repository index bundle loader & thread-safe mtime-invalidated cache (Agent 3, Phase 1).

Reads the canonical index files produced by Agent 2 under `data/repos/{repo_id}/indexes/`:
  - evidence.json          (list[EvidenceObject])
  - embeddings.npy         (float32 (N, dim), L2-normalized)
  - embedding_ids.json     (list[str])
  - index_meta.json        (IndexMeta)
  - graph.json             (CodeGraphData)
  - cross_modal_links.json (list[CrossModalLink])

Rebuilds BM25Okapi in memory using `app.core.text.code_tokenize` and builds a `networkx.DiGraph`
plus symbol/file/cross-modal lookup maps. Missing optional files degrade cleanly to empty
structures with explanatory entries in `limitations`.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import networkx as nx
import numpy as np
from rank_bm25 import BM25Okapi

from app.config import settings
from app.core.storage import (
    EMBEDDING_IDS_FILE,
    EMBEDDINGS_FILE,
    EVIDENCE_FILE,
    GRAPH_FILE,
    INDEX_META_FILE,
    LINKS_FILE,
    UnsafePathError,
    normalize_rel_path,
    read_json,
)
from app.core.text import code_tokenize
from app.schemas.evidence import CrossModalLink, EvidenceObject
from app.schemas.graph import CodeGraphData, GraphEdge, GraphEdgeKind, SymbolEntry
from app.schemas.repository import IndexMeta

logger = logging.getLogger(__name__)


@dataclass
class RepoIndexBundle:
    """In-memory read-only search and graph structures for a single ingested repository."""

    repo_id: str
    evidence: dict[str, EvidenceObject] = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)
    embeddings: Optional[np.ndarray] = None
    embedding_ids: list[str] = field(default_factory=list)
    vector_disabled_reason: Optional[str] = None
    index_meta: Optional[IndexMeta] = None
    bm25: Optional[BM25Okapi] = None
    graph_data: CodeGraphData = field(default_factory=lambda: CodeGraphData(repo_id=""))
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)
    symbols_by_id: dict[str, SymbolEntry] = field(default_factory=dict)
    symbol_lookup: dict[str, list[str]] = field(default_factory=dict)
    symbol_to_evidence: dict[str, list[str]] = field(default_factory=dict)
    file_to_evidence: dict[str, list[str]] = field(default_factory=dict)
    file_to_evidence_lower: dict[str, list[str]] = field(default_factory=dict)
    artifact_to_evidence: dict[str, list[str]] = field(default_factory=dict)
    links: list[CrossModalLink] = field(default_factory=list)
    links_by_entity: dict[str, list[CrossModalLink]] = field(default_factory=dict)
    links_by_file: dict[str, list[CrossModalLink]] = field(default_factory=dict)
    links_by_evidence: dict[str, list[CrossModalLink]] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)

    @property
    def vector_enabled(self) -> bool:
        return self.embeddings is not None and len(self.embedding_ids) > 0


# Cache keyed by repo_id -> (cache_stamp, RepoIndexBundle)
_BUNDLE_CACHE: dict[str, tuple[tuple[Optional[float], Optional[float]], RepoIndexBundle]] = {}
_CACHE_LOCK = threading.Lock()


def _safe_mtime(path: Path) -> Optional[float]:
    try:
        return path.stat().st_mtime if path.exists() else None
    except OSError:
        return None


def _cache_stamp(repo_id: str) -> tuple[Optional[float], Optional[float]]:
    meta_mtime = _safe_mtime(settings.repo_index_file(repo_id, INDEX_META_FILE))
    ev_mtime = _safe_mtime(settings.repo_index_file(repo_id, EVIDENCE_FILE))
    return (meta_mtime, ev_mtime)


def clear_bundle_cache(repo_id: Optional[str] = None) -> None:
    """Clear cached bundles (all or for a specific repo_id)."""
    with _CACHE_LOCK:
        if repo_id is None:
            _BUNDLE_CACHE.clear()
        else:
            _BUNDLE_CACHE.pop(repo_id, None)


def _norm_path_safe(raw: str) -> str:
    try:
        return normalize_rel_path(raw)
    except UnsafePathError:
        return (raw or "").replace("\\", "/").strip().lstrip("./")


def _append_unique(mapping: dict[str, list[str]], key: str, value: str) -> None:
    if not key:
        return
    bucket = mapping.setdefault(key, [])
    if value not in bucket:
        bucket.append(value)


def _load_evidence(repo_id: str, limitations: list[str]) -> tuple[dict[str, EvidenceObject], list[str]]:
    path = settings.repo_index_file(repo_id, EVIDENCE_FILE)
    if not path.exists():
        limitations.append("Evidence index (evidence.json) is missing; retrieval pool is empty.")
        return {}, []
    try:
        raw = read_json(path, default=[])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to read %s: %s", path, exc)
        limitations.append(f"Failed to read evidence.json: {exc}")
        return {}, []

    if not isinstance(raw, list):
        limitations.append("evidence.json has invalid format (expected JSON array).")
        return {}, []

    evidence_map: dict[str, EvidenceObject] = {}
    ordered_ids: list[str] = []
    skipped = 0
    for item in raw:
        try:
            ev = EvidenceObject.model_validate(item)
            if ev.evidence_id not in evidence_map:
                evidence_map[ev.evidence_id] = ev
                ordered_ids.append(ev.evidence_id)
        except Exception as exc:  # noqa: BLE001
            skipped += 1
            logger.debug("Skipping invalid EvidenceObject in %s: %s", repo_id, exc)
    if skipped:
        limitations.append(f"Skipped {skipped} malformed evidence record(s) while loading evidence.json.")
    return evidence_map, ordered_ids


def _load_embeddings(
    repo_id: str,
    evidence_map: dict[str, EvidenceObject],
    limitations: list[str],
) -> tuple[Optional[np.ndarray], list[str], Optional[IndexMeta], Optional[str]]:
    meta_path = settings.repo_index_file(repo_id, INDEX_META_FILE)
    emb_path = settings.repo_index_file(repo_id, EMBEDDINGS_FILE)
    ids_path = settings.repo_index_file(repo_id, EMBEDDING_IDS_FILE)

    index_meta: Optional[IndexMeta] = None
    if meta_path.exists():
        try:
            raw_meta = read_json(meta_path)
            if isinstance(raw_meta, dict):
                index_meta = IndexMeta.model_validate(raw_meta)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to parse index_meta.json for %s: %s", repo_id, exc)
            reason = f"Vector search disabled: failed to parse index_meta.json ({exc})."
            limitations.append(reason)
            return None, [], None, reason

    if not emb_path.exists() or not ids_path.exists():
        reason = "Vector search disabled: embedding files (embeddings.npy / embedding_ids.json) are not present; using BM25 and graph retrieval."
        limitations.append(reason)
        return None, [], index_meta, reason

    if index_meta is None:
        reason = "Vector search disabled: index_meta.json is missing so embedding model/dimension cannot be verified."
        limitations.append(reason)
        return None, [], None, reason

    if (
        index_meta.embedding_model != settings.gemini_embedding_model
        or index_meta.embedding_dim != settings.gemini_embedding_dim
    ):
        reason = (
            f"Vector search disabled: index was built with {index_meta.embedding_model}@{index_meta.embedding_dim}, "
            f"but current settings expect {settings.gemini_embedding_model}@{settings.gemini_embedding_dim}."
        )
        limitations.append(reason)
        return None, [], index_meta, reason

    try:
        emb_ids_raw = read_json(ids_path, default=[])
        if not isinstance(emb_ids_raw, list):
            raise ValueError("embedding_ids.json is not a list")
        emb_ids = [str(eid) for eid in emb_ids_raw]
        matrix = np.load(emb_path, allow_pickle=False)
        matrix = np.asarray(matrix, dtype=np.float32)
    except Exception as exc:  # noqa: BLE001
        reason = f"Vector search disabled: could not load embeddings ({exc})."
        limitations.append(reason)
        return None, [], index_meta, reason

    if matrix.ndim != 2 or matrix.shape[0] == 0:
        reason = "Vector search disabled: embeddings matrix is empty or has invalid shape."
        limitations.append(reason)
        return None, [], index_meta, reason

    if matrix.shape[0] != len(emb_ids) or matrix.shape[1] != settings.gemini_embedding_dim:
        reason = (
            f"Vector search disabled: embeddings shape {matrix.shape} does not match "
            f"{len(emb_ids)} ids x dim {settings.gemini_embedding_dim}."
        )
        limitations.append(reason)
        return None, [], index_meta, reason

    # Filter out any embedding rows referencing missing evidence IDs just in case.
    valid_indices = [i for i, eid in enumerate(emb_ids) if eid in evidence_map]
    if not valid_indices:
        reason = "Vector search disabled: no embedding IDs match loaded evidence."
        limitations.append(reason)
        return None, [], index_meta, reason
    if len(valid_indices) != len(emb_ids):
        matrix = matrix[valid_indices]
        emb_ids = [emb_ids[i] for i in valid_indices]

    # Ensure L2 normalization for exact cosine similarity via dot product.
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = (matrix / np.where(norms == 0, 1.0, norms)).astype(np.float32)

    if index_meta.embedding_truncated:
        limitations.append(
            f"Vector index covers {len(emb_ids)}/{index_meta.total_evidence} evidence chunks (embedding cap reached); BM25 covers all chunks."
        )

    return matrix, emb_ids, index_meta, None


def _build_bm25(
    evidence_map: dict[str, EvidenceObject],
    ordered_ids: list[str],
    limitations: list[str],
) -> Optional[BM25Okapi]:
    if not ordered_ids:
        return None
    corpus: list[list[str]] = []
    non_empty = False
    for eid in ordered_ids:
        ev = evidence_map[eid]
        raw_text = f"{ev.file_path} {' '.join(ev.symbol_names)} {ev.content}"
        toks = code_tokenize(raw_text)
        if toks:
            non_empty = True
        corpus.append(toks)
    if not non_empty:
        limitations.append("BM25 index unavailable: all evidence chunks produced empty token lists.")
        return None
    return BM25Okapi(corpus)


def _add_graph_edge(graph: nx.DiGraph, edge: GraphEdge) -> None:
    if not graph.has_node(edge.source_id):
        node_type = "unresolved" if edge.source_id.startswith("unresolved::") else "module"
        graph.add_node(edge.source_id, type=node_type, file_path=edge.source_file)
    if not graph.has_node(edge.target_id):
        node_type = "unresolved" if (not edge.resolved or edge.target_id.startswith("unresolved::")) else "module"
        graph.add_node(edge.target_id, type=node_type, file_path=edge.target_file)

    if graph.has_edge(edge.source_id, edge.target_id):
        data = graph[edge.source_id][edge.target_id]
        kinds: list[str] = data.setdefault("kinds", [])
        if edge.kind.value not in kinds:
            kinds.append(edge.kind.value)
        edges_list: list[GraphEdge] = data.setdefault("edges", [])
        edges_list.append(edge)
        data["resolved"] = bool(data.get("resolved", True) and edge.resolved)
    else:
        graph.add_edge(
            edge.source_id,
            edge.target_id,
            kind=edge.kind.value,
            kinds=[edge.kind.value],
            source_file=edge.source_file,
            target_file=edge.target_file,
            line_number=edge.line_number,
            resolved=edge.resolved,
            edges=[edge],
        )


def _load_graph(
    repo_id: str,
    limitations: list[str],
) -> tuple[CodeGraphData, nx.DiGraph, dict[str, SymbolEntry], dict[str, list[str]]]:
    path = settings.repo_index_file(repo_id, GRAPH_FILE)
    graph = nx.DiGraph()
    symbols_by_id: dict[str, SymbolEntry] = {}
    symbol_lookup: dict[str, list[str]] = {}

    if not path.exists():
        limitations.append("Code graph (graph.json) is missing; symbol lookup and graph traversal are limited.")
        return CodeGraphData(repo_id=repo_id), graph, symbols_by_id, symbol_lookup

    try:
        raw = read_json(path)
        graph_data = CodeGraphData.model_validate(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to parse graph.json for %s: %s", repo_id, exc)
        limitations.append(f"Failed to parse graph.json: {exc}")
        return CodeGraphData(repo_id=repo_id), graph, symbols_by_id, symbol_lookup

    for sym in graph_data.symbols:
        symbols_by_id[sym.symbol_id] = sym
        norm_fp = _norm_path_safe(sym.file_path)
        graph.add_node(
            sym.symbol_id,
            type="symbol",
            name=sym.name,
            qualified_name=sym.qualified_name,
            kind=sym.kind.value,
            file_path=norm_fp,
            start_line=sym.start_line,
            end_line=sym.end_line,
            route=sym.route,
        )
        if not graph.has_node(norm_fp):
            graph.add_node(norm_fp, type="module", file_path=norm_fp)

        _append_unique(symbol_lookup, sym.symbol_id.lower(), sym.symbol_id)
        _append_unique(symbol_lookup, sym.name.lower(), sym.symbol_id)
        _append_unique(symbol_lookup, sym.qualified_name.lower(), sym.symbol_id)
        if sym.route:
            route_low = sym.route.strip().lower()
            _append_unique(symbol_lookup, route_low, sym.symbol_id)
            parts = route_low.split(None, 1)
            if len(parts) == 2:
                _append_unique(symbol_lookup, parts[1].strip(), sym.symbol_id)

    for edge in graph_data.edges:
        _add_graph_edge(graph, edge)

    # Ensure module_dependencies are represented in the DiGraph even if not duplicated in edges.
    for src_file, targets in graph_data.module_dependencies.items():
        src_norm = _norm_path_safe(src_file)
        if not graph.has_node(src_norm):
            graph.add_node(src_norm, type="module", file_path=src_norm)
        for tgt_file in targets:
            tgt_norm = _norm_path_safe(tgt_file)
            if not graph.has_node(tgt_norm):
                graph.add_node(tgt_norm, type="module", file_path=tgt_norm)
            if not graph.has_edge(src_norm, tgt_norm):
                _add_graph_edge(
                    graph,
                    GraphEdge(
                        source_id=src_norm,
                        target_id=tgt_norm,
                        kind=GraphEdgeKind.IMPORTS,
                        source_file=src_norm,
                        target_file=tgt_norm,
                        resolved=True,
                    ),
                )

    return graph_data, graph, symbols_by_id, symbol_lookup


def _load_links(
    repo_id: str,
    limitations: list[str],
) -> tuple[
    list[CrossModalLink],
    dict[str, list[CrossModalLink]],
    dict[str, list[CrossModalLink]],
    dict[str, list[CrossModalLink]],
]:
    path = settings.repo_index_file(repo_id, LINKS_FILE)
    links: list[CrossModalLink] = []
    links_by_entity: dict[str, list[CrossModalLink]] = {}
    links_by_file: dict[str, list[CrossModalLink]] = {}
    links_by_evidence: dict[str, list[CrossModalLink]] = {}

    if not path.exists():
        limitations.append("Cross-modal links (cross_modal_links.json) are not present.")
        return links, links_by_entity, links_by_file, links_by_evidence

    try:
        raw = read_json(path, default=[])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to read cross_modal_links.json for %s: %s", repo_id, exc)
        limitations.append(f"Failed to read cross_modal_links.json: {exc}")
        return links, links_by_entity, links_by_file, links_by_evidence

    if not isinstance(raw, list):
        limitations.append("cross_modal_links.json has invalid format.")
        return links, links_by_entity, links_by_file, links_by_evidence

    for item in raw:
        try:
            link = CrossModalLink.model_validate(item)
        except Exception:  # noqa: BLE001
            continue
        links.append(link)

        ent_key = link.source_entity.strip().lower()
        if ent_key:
            links_by_entity.setdefault(ent_key, []).append(link)
        if link.target_symbol:
            ts_low = link.target_symbol.strip().lower()
            links_by_entity.setdefault(ts_low, []).append(link)
            if "::" in ts_low:
                links_by_entity.setdefault(ts_low.split("::", 1)[1], []).append(link)

        for fp in (link.source_file_path, link.target_file_path):
            norm = _norm_path_safe(fp)
            if norm:
                links_by_file.setdefault(norm, []).append(link)
                links_by_file.setdefault(norm.lower(), []).append(link)

        for eid in (link.source_evidence_id, link.target_evidence_id):
            if eid:
                links_by_evidence.setdefault(eid, []).append(link)

    return links, links_by_entity, links_by_file, links_by_evidence


def _build_lookup_maps(
    evidence_map: dict[str, EvidenceObject],
    ordered_ids: list[str],
    symbols_by_id: dict[str, SymbolEntry],
) -> tuple[
    dict[str, list[str]],
    dict[str, list[str]],
    dict[str, list[str]],
    dict[str, list[str]],
]:
    file_to_evidence: dict[str, list[str]] = {}
    file_to_evidence_lower: dict[str, list[str]] = {}
    artifact_to_evidence: dict[str, list[str]] = {}
    symbol_to_evidence: dict[str, list[str]] = {}

    for eid in ordered_ids:
        ev = evidence_map[eid]
        norm_fp = _norm_path_safe(ev.file_path)
        _append_unique(file_to_evidence, norm_fp, eid)
        _append_unique(file_to_evidence_lower, norm_fp.lower(), eid)

        if ev.artifact_ref:
            norm_art = _norm_path_safe(ev.artifact_ref)
            _append_unique(artifact_to_evidence, norm_art, eid)
            _append_unique(artifact_to_evidence, norm_art.lower(), eid)

        for sid in ev.symbol_ids:
            _append_unique(symbol_to_evidence, sid, eid)

    # Sort per-file evidence chunks in natural document order (line / page).
    def _sort_key(eid: str) -> tuple[int, int, str]:
        ev = evidence_map[eid]
        return (ev.start_line or 0, ev.page_number or 0, eid)

    for fp in file_to_evidence:
        file_to_evidence[fp].sort(key=_sort_key)
    for fp_low in file_to_evidence_lower:
        file_to_evidence_lower[fp_low].sort(key=_sort_key)

    # Backfill symbol_to_evidence by file + line-range overlap or symbol_names if symbol_ids wasn't populated.
    for sid, sym in symbols_by_id.items():
        if symbol_to_evidence.get(sid):
            continue
        norm_fp = _norm_path_safe(sym.file_path)
        candidates = file_to_evidence.get(norm_fp) or file_to_evidence_lower.get(norm_fp.lower(), [])
        for eid in candidates:
            ev = evidence_map[eid]
            if sym.name in ev.symbol_names or sym.qualified_name in ev.symbol_names:
                _append_unique(symbol_to_evidence, sid, eid)
            elif ev.start_line is not None and ev.end_line is not None:
                if ev.start_line <= sym.end_line and sym.start_line <= ev.end_line:
                    _append_unique(symbol_to_evidence, sid, eid)

    return symbol_to_evidence, file_to_evidence, file_to_evidence_lower, artifact_to_evidence


def _build_bundle(repo_id: str) -> RepoIndexBundle:
    limitations: list[str] = []
    evidence_map, ordered_ids = _load_evidence(repo_id, limitations)
    embeddings, embedding_ids, index_meta, vector_disabled_reason = _load_embeddings(
        repo_id, evidence_map, limitations
    )
    bm25 = _build_bm25(evidence_map, ordered_ids, limitations)
    graph_data, graph, symbols_by_id, symbol_lookup = _load_graph(repo_id, limitations)
    links, links_by_entity, links_by_file, links_by_evidence = _load_links(repo_id, limitations)
    symbol_to_evidence, file_to_evidence, file_to_evidence_lower, artifact_to_evidence = _build_lookup_maps(
        evidence_map, ordered_ids, symbols_by_id
    )

    return RepoIndexBundle(
        repo_id=repo_id,
        evidence=evidence_map,
        evidence_ids=ordered_ids,
        embeddings=embeddings,
        embedding_ids=embedding_ids,
        vector_disabled_reason=vector_disabled_reason,
        index_meta=index_meta,
        bm25=bm25,
        graph_data=graph_data,
        graph=graph,
        symbols_by_id=symbols_by_id,
        symbol_lookup=symbol_lookup,
        symbol_to_evidence=symbol_to_evidence,
        file_to_evidence=file_to_evidence,
        file_to_evidence_lower=file_to_evidence_lower,
        artifact_to_evidence=artifact_to_evidence,
        links=links,
        links_by_entity=links_by_entity,
        links_by_file=links_by_file,
        links_by_evidence=links_by_evidence,
        limitations=limitations,
    )


def get_bundle(repo_id: str) -> RepoIndexBundle:
    """
    Load (or return cached) `RepoIndexBundle` for `repo_id`.
    Cache invalidates automatically when `index_meta.json` or `evidence.json` mtime changes.
    """
    stamp = _cache_stamp(repo_id)
    with _CACHE_LOCK:
        cached = _BUNDLE_CACHE.get(repo_id)
        if cached is not None and cached[0] == stamp:
            return cached[1]

    bundle = _build_bundle(repo_id)

    with _CACHE_LOCK:
        _BUNDLE_CACHE[repo_id] = (stamp, bundle)
    return bundle
