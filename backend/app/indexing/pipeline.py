"""
Agent 2 — End-to-End Ingestion Pipeline & Dev CLI (Partitions 2 & 3).

Implements `IngestionPipelineProtocol` in `IngestionPipeline` (zero-arg constructor):
  `cb(PREPROCESSING)` -> deterministic parsers (thread pool, per-file try/except)
  -> visual parser (Gemini vision + deterministic SVG)
  -> `cb(INDEXING)` -> evidence store -> vector index -> code graph -> cross-modal linker
  -> health check -> `cb(final status, health)` -> return `HealthCheckResult`.

Also provides a standalone dev CLI (usable before Agent 1 merges):
    python -m app.indexing.pipeline --source <dir> --repo-id dev_sample [--include-paths src,docs]
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.config import settings
from app.core.file_types import (
    BINARY_OK,
    classify_file,
    is_secret_file,
    is_skipped_dir,
    looks_binary,
)
from app.core.storage import (
    UnsafePathError,
    normalize_rel_path,
    safe_resolve,
    write_json_atomic,
)
from app.indexing.code_graph import build_code_graph
from app.indexing.cross_modal_linker import build_cross_modal_links
from app.indexing.evidence_store import deduplicate_evidence, save_evidence
from app.indexing.health_check import compute_health_check
from app.indexing.vector_index import build_vector_index
from app.interfaces import StatusUpdateCallback
from app.preprocessing import ParsedFile, VisualCandidate
from app.preprocessing.api_sql_parser import parse_api_or_sql_file
from app.preprocessing.code_parser import parse_code_file
from app.preprocessing.doc_parser import parse_doc_file
from app.preprocessing.fallback_parser import parse_fallback_file
from app.preprocessing.log_test_parser import parse_log_or_test_file
from app.preprocessing.visual_parser import parse_visual_candidates
from app.schemas.evidence import EvidenceObject
from app.schemas.graph import GraphEdge, SymbolEntry
from app.schemas.repository import (
    FailedFileRecord,
    FileCategory,
    FileManifestEntry,
    HealthCheckResult,
    IngestionStatus,
    InputType,
    RepositoryManifest,
)

logger = logging.getLogger(__name__)

_TEXT_FALLBACK_CATEGORIES = {
    FileCategory.SOURCE_CODE,
    FileCategory.DOCUMENTATION,
    FileCategory.CONFIG,
    FileCategory.LOG,
    FileCategory.TEST_REPORT,
    FileCategory.API_SPEC,
    FileCategory.SQL_SCHEMA,
}


class IngestionPipeline:
    """Real Partition 2 + 3 pipeline loaded by `app.interfaces.load_ingestion_pipeline()`."""

    def __init__(self) -> None:
        self.last_run_stats: dict[str, object] = {}

    @staticmethod
    def _notify(
        callback: Optional[StatusUpdateCallback],
        repo_id: str,
        status: IngestionStatus,
        health: Optional[HealthCheckResult],
        message: Optional[str],
    ) -> None:
        if callback is None:
            return
        try:
            callback(repo_id, status, health, message)
        except Exception as exc:  # noqa: BLE001
            logger.warning("status_callback raised for repo %s (%s): %s", repo_id, status.value, exc)

    @staticmethod
    def _parse_single_entry(repo_id: str, entry: FileManifestEntry) -> tuple[FileManifestEntry, ParsedFile, bool]:
        """
        Parse one non-image manifest entry safely inside the repository sandbox.
        Returns `(entry, ParsedFile, parsed_ok)`.
        """
        try:
            rel_path = normalize_rel_path(entry.relative_path)
            abs_path = safe_resolve(repo_id, rel_path, root="source")
        except UnsafePathError as exc:
            pf = ParsedFile(
                failures=[
                    FailedFileRecord(
                        relative_path=entry.relative_path,
                        category=entry.category,
                        stage="parsing",
                        reason=f"Unsafe path rejected: {exc}",
                        fallback_applied=False,
                    )
                ]
            )
            return entry, pf, False

        if not abs_path.is_file() or abs_path.is_symlink():
            pf = ParsedFile(
                failures=[
                    FailedFileRecord(
                        relative_path=rel_path,
                        category=entry.category,
                        stage="parsing",
                        reason="File missing or symlink skipped.",
                        fallback_applied=False,
                    )
                ]
            )
            return entry, pf, False

        try:
            if entry.category == FileCategory.SOURCE_CODE:
                parsed = parse_code_file(repo_id, entry, abs_path)
            elif entry.category in {FileCategory.DOCUMENTATION, FileCategory.CONFIG, FileCategory.PDF}:
                parsed = parse_doc_file(repo_id, entry, abs_path)
            elif entry.category in {FileCategory.LOG, FileCategory.TEST_REPORT}:
                parsed = parse_log_or_test_file(repo_id, entry, abs_path)
            elif entry.category in {FileCategory.API_SPEC, FileCategory.SQL_SCHEMA}:
                parsed = parse_api_or_sql_file(repo_id, entry, abs_path)
            else:
                return entry, ParsedFile(), True
            return entry, parsed, True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Primary parser failed for %s (%s): %s", rel_path, entry.category.value, exc)
            if entry.category in _TEXT_FALLBACK_CATEGORIES:
                fb = parse_fallback_file(repo_id, entry, abs_path, reason=f"{type(exc).__name__}: {exc}")
                return entry, fb, bool(fb.evidence)
            pf = ParsedFile(
                failures=[
                    FailedFileRecord(
                        relative_path=rel_path,
                        category=entry.category,
                        stage="parsing",
                        reason=f"{type(exc).__name__}: {exc}",
                        fallback_applied=False,
                    )
                ]
            )
            return entry, pf, False

    def run(
        self,
        manifest: RepositoryManifest,
        status_callback: Optional[StatusUpdateCallback] = None,
    ) -> HealthCheckResult:
        t0 = time.perf_counter()
        repo_id = manifest.repo_id
        timings: dict[str, float] = {}
        total_gemini_calls = 0

        self._notify(status_callback, repo_id, IngestionStatus.PREPROCESSING, None, "Starting multimodal preprocessing")

        included_entries = [f for f in manifest.files if f.category != FileCategory.UNSUPPORTED]
        non_image_entries = [f for f in included_entries if f.category != FileCategory.IMAGE]
        image_entries = [f for f in included_entries if f.category == FileCategory.IMAGE]

        all_evidence: list[EvidenceObject] = []
        all_symbols: list[SymbolEntry] = []
        all_edges: list[GraphEdge] = []
        all_failures: list[FailedFileRecord] = []
        all_limitations: list[str] = []
        visual_candidates: list[VisualCandidate] = []
        referenced_images: set[str] = set()
        repo_files: set[str] = set()

        parsed_ok_files: set[str] = set()

        # ----------------------------------------------------- Stage 1: Deterministic parsers
        t_parse = time.perf_counter()
        max_workers = max(1, settings.ingestion_worker_threads)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(self._parse_single_entry, repo_id, e) for e in non_image_entries]
            for fut in as_completed(futures):
                entry, parsed, ok = fut.result()
                try:
                    norm_rel = normalize_rel_path(entry.relative_path)
                    repo_files.add(norm_rel)
                except UnsafePathError:
                    norm_rel = entry.relative_path

                all_evidence.extend(parsed.evidence)
                all_symbols.extend(parsed.symbols)
                all_edges.extend(parsed.edges)
                all_failures.extend(parsed.failures)
                visual_candidates.extend(parsed.visual_candidates)

                for ev in parsed.evidence:
                    refs = ev.metadata.get("image_refs")
                    if isinstance(refs, list):
                        for r in refs:
                            if isinstance(r, str):
                                referenced_images.add(r)

                if ok:
                    parsed_ok_files.add(norm_rel)

        timings["deterministic_parsing_s"] = round(time.perf_counter() - t_parse, 3)

        # ----------------------------------------------------- Stage 2: Visual parsing
        t_vis = time.perf_counter()
        for img_entry in image_entries:
            try:
                norm_rel = normalize_rel_path(img_entry.relative_path)
                repo_files.add(norm_rel)
            except UnsafePathError as exc:
                all_failures.append(
                    FailedFileRecord(
                        relative_path=img_entry.relative_path,
                        category=img_entry.category,
                        stage="vision",
                        reason=f"Unsafe path rejected: {exc}",
                        fallback_applied=False,
                    )
                )
                continue
            visual_candidates.append(
                VisualCandidate(
                    file_path=norm_rel,
                    artifact_ref=norm_rel,
                    artifact_root="source",
                    page_number=None,
                    source_category=FileCategory.IMAGE,
                )
            )

        vis_res = parse_visual_candidates(
            repo_id,
            visual_candidates,
            referenced_image_paths=referenced_images,
        )
        all_evidence.extend(vis_res.evidence)
        all_failures.extend(vis_res.failures)
        all_limitations.extend(vis_res.limitations)
        total_gemini_calls += vis_res.gemini_calls

        # Images that succeeded or were intentionally skipped (tiny/decorative) count toward coverage;
        # images that produced a vision failure do not.
        failed_vis_paths = {f.relative_path for f in vis_res.failures}
        for img_entry in image_entries:
            try:
                norm_rel = normalize_rel_path(img_entry.relative_path)
            except UnsafePathError:
                continue
            if norm_rel not in failed_vis_paths:
                parsed_ok_files.add(norm_rel)

        timings["visual_parsing_s"] = round(time.perf_counter() - t_vis, 3)

        # Deterministic ordering & deduplication of evidence
        all_evidence = deduplicate_evidence(all_evidence)
        all_evidence.sort(key=lambda e: (e.file_path, e.start_line or 0, e.page_number or 0, e.evidence_id))

        # ----------------------------------------------------- Stage 3: Indexing
        self._notify(
            status_callback,
            repo_id,
            IngestionStatus.INDEXING,
            None,
            f"Building indexes for {len(all_evidence)} evidence objects",
        )

        t_ev = time.perf_counter()
        save_evidence(repo_id, all_evidence)
        timings["evidence_store_s"] = round(time.perf_counter() - t_ev, 3)

        t_vec = time.perf_counter()
        vec_res = build_vector_index(repo_id, all_evidence)
        all_limitations.extend(vec_res.limitations)
        total_gemini_calls += vec_res.gemini_calls
        timings["vector_index_s"] = round(time.perf_counter() - t_vec, 3)

        t_graph = time.perf_counter()
        graph = build_code_graph(repo_id, all_symbols, all_edges, repo_files, save=True)
        timings["code_graph_s"] = round(time.perf_counter() - t_graph, 3)

        t_links = time.perf_counter()
        link_res = build_cross_modal_links(repo_id, all_evidence, graph, save=True)
        all_limitations.extend(link_res.limitations)
        total_gemini_calls += link_res.gemini_calls
        timings["cross_modal_links_s"] = round(time.perf_counter() - t_links, 3)

        # ----------------------------------------------------- Stage 4: Health Check
        health = compute_health_check(
            repo_id,
            manifest,
            all_evidence,
            graph,
            link_res.links,
            vector_index_ready=vec_res.ready,
            visual_degraded=vis_res.degraded,
            embedding_degraded=vec_res.degraded,
            failed_files=all_failures,
            limitations=all_limitations,
            parsed_ok_count=len(parsed_ok_files),
            included_files_count=len(included_entries),
        )

        timings["total_s"] = round(time.perf_counter() - t0, 3)
        self.last_run_stats = {
            "repo_id": repo_id,
            "timings": timings,
            "gemini_calls": total_gemini_calls,
            "evidence_count": len(all_evidence),
            "symbol_count": len(graph.symbols),
            "edge_count": len(graph.edges),
            "link_count": len(link_res.links),
            "status": health.status.value,
        }
        logger.info(
            "Ingestion finished repo=%s status=%s evidence=%d symbols=%d edges=%d links=%d gemini_calls=%d timings=%s",
            repo_id,
            health.status.value,
            len(all_evidence),
            len(graph.symbols),
            len(graph.edges),
            len(link_res.links),
            total_gemini_calls,
            timings,
        )

        self._notify(status_callback, repo_id, health.status, health, None)
        return health


# ==============================================================================
# Dev CLI helper (builds a local manifest + runs IngestionPipeline before Agent 1 merges)
# ==============================================================================
def build_local_manifest(
    source_dir: Path,
    repo_id: str,
    *,
    include_paths: Optional[list[str]] = None,
) -> RepositoryManifest:
    """
    Copy `source_dir` into `settings.repo_source_dir(repo_id)` (skipping ignored/secret/symlink files),
    classify files using `app.core.file_types.classify_file`, write `manifest.json`, and return it.
    """
    src_root = source_dir.resolve()
    if not src_root.is_dir():
        raise FileNotFoundError(f"Source directory does not exist: {src_root}")

    dest_source = settings.repo_source_dir(repo_id)
    if dest_source.exists():
        shutil.rmtree(dest_source)
    dest_source.mkdir(parents=True, exist_ok=True)

    prefixes = [normalize_rel_path(p).rstrip("/") for p in (include_paths or []) if p.strip()]
    max_file_bytes = settings.max_file_size_mb * 1024 * 1024

    total_discovered = 0
    filtered_out = 0
    category_counts: dict[str, int] = {}
    entries: list[FileManifestEntry] = []

    for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not is_skipped_dir(d))
        cur_dir = Path(dirpath)
        for fname in sorted(filenames):
            fpath = cur_dir / fname
            if fpath.is_symlink() or not fpath.is_file():
                filtered_out += 1
                continue

            rel_raw = fpath.relative_to(src_root).as_posix()
            try:
                rel_path = normalize_rel_path(rel_raw)
            except UnsafePathError:
                filtered_out += 1
                continue

            total_discovered += 1

            if prefixes and not any(rel_path == pref or rel_path.startswith(pref + "/") for pref in prefixes):
                filtered_out += 1
                continue

            if is_secret_file(rel_path):
                filtered_out += 1
                continue

            size_bytes = fpath.stat().st_size
            if size_bytes > max_file_bytes:
                filtered_out += 1
                continue

            with fpath.open("rb") as fh:
                head = fh.read(8192)

            cat, lang = classify_file(rel_path, head)
            if cat == FileCategory.UNSUPPORTED:
                filtered_out += 1
                continue
            if cat not in BINARY_OK and looks_binary(head):
                filtered_out += 1
                continue

            dest_file = dest_source / rel_path
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fpath, dest_file)

            sha = hashlib.sha256(dest_file.read_bytes()).hexdigest()
            entries.append(
                FileManifestEntry(
                    relative_path=rel_path,
                    category=cat,
                    language=lang,
                    size_bytes=size_bytes,
                    sha256=sha,
                    extension=fpath.suffix.lower(),
                )
            )
            category_counts[cat.value] = category_counts.get(cat.value, 0) + 1

    manifest = RepositoryManifest(
        repo_id=repo_id,
        owner_user_id="dev_cli",
        name=src_root.name,
        input_type=InputType.ZIP_UPLOAD,
        include_paths=prefixes,
        created_at=datetime.now(timezone.utc),
        total_files_discovered=total_discovered,
        total_files_included=len(entries),
        filtered_out_count=filtered_out,
        category_counts=category_counts,
        files=entries,
    )
    write_json_atomic(settings.repo_manifest_path(repo_id), manifest.model_dump(mode="json"))
    return manifest


def _cli_main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="CodeSense Agent 2 Ingestion Pipeline Dev CLI")
    parser.add_argument("--source", required=True, help="Local directory to copy and ingest")
    parser.add_argument("--repo-id", default="dev_sample", help="Repository ID under data/repos/<repo-id>")
    parser.add_argument(
        "--include-paths",
        default="",
        help="Optional comma-separated POSIX path prefixes limiting ingestion scope",
    )
    args = parser.parse_args()

    include_list = [p.strip() for p in args.include_paths.split(",") if p.strip()]
    manifest = build_local_manifest(Path(args.source), args.repo_id, include_paths=include_list)
    print(
        f"Manifest built: repo_id={manifest.repo_id} discovered={manifest.total_files_discovered} "
        f"included={manifest.total_files_included} categories={manifest.category_counts}"
    )

    def _print_cb(rid: str, status: IngestionStatus, _health: Optional[HealthCheckResult], msg: Optional[str]) -> None:
        print(f"[STATUS] repo={rid} -> {status.value}" + (f" ({msg})" if msg else ""))

    pipeline = IngestionPipeline()
    health = pipeline.run(manifest, status_callback=_print_cb)
    print("\n=== HealthCheckResult ===")
    print(health.model_dump_json(indent=2))
    print("\n=== Run Stats ===")
    print(pipeline.last_run_stats)
    return 0 if health.status != IngestionStatus.FAILED else 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())
