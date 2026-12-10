"""
Agent 2 — Ingestion Health Check evaluator (Partition 3).

Computes `HealthCheckResult`:
  - `parser_coverage_ratio = parsed_ok / max(1, included_files)`
  - `FAILED` if zero evidence objects were produced
  - `PARTIAL_READY` if vector index is missing, visual/embedding stage degraded, or coverage < 0.9
  - `READY` otherwise
  - Populates `ModalityAvailability`, `IndexReadiness`, counts, `limitations`, and `failed_files` (capped at 200).
"""

from __future__ import annotations

from typing import Optional

from app.config import settings
from app.core.storage import EVIDENCE_FILE, GRAPH_FILE, LINKS_FILE
from app.schemas.evidence import CrossModalLink, EvidenceObject, Modality
from app.schemas.graph import CodeGraphData
from app.schemas.repository import (
    FailedFileRecord,
    FileCategory,
    HealthCheckResult,
    IndexReadiness,
    IngestionStatus,
    ModalityAvailability,
    RepositoryManifest,
)

MAX_FAILED_FILES_REPORTED = 200


def compute_health_check(
    repo_id: str,
    manifest: RepositoryManifest,
    evidence: list[EvidenceObject],
    graph: CodeGraphData,
    links: list[CrossModalLink],
    *,
    vector_index_ready: bool,
    visual_degraded: bool,
    embedding_degraded: bool,
    failed_files: list[FailedFileRecord],
    limitations: list[str],
    parsed_ok_count: int,
    included_files_count: Optional[int] = None,
) -> HealthCheckResult:
    """Compute final `HealthCheckResult` after all preprocessing & indexing stages complete."""
    if included_files_count is None:
        included_files_count = len([f for f in manifest.files if f.category != FileCategory.UNSUPPORTED])

    coverage = min(1.0, max(0.0, round(parsed_ok_count / max(1, included_files_count), 4)))

    present_modalities = {ev.modality for ev in evidence}
    has_pdf_images = any(ev.modality == Modality.IMAGE and ev.page_number is not None for ev in evidence)

    modalities = ModalityAvailability(
        code=Modality.CODE in present_modalities,
        docs=(Modality.DOCUMENTATION in present_modalities) or (Modality.CONFIG in present_modalities),
        pdfs=(Modality.PDF in present_modalities) or has_pdf_images,
        images=Modality.IMAGE in present_modalities,
        logs_and_tests=(Modality.LOG in present_modalities) or (Modality.TEST_REPORT in present_modalities),
        api_and_sql=(Modality.API_SPEC in present_modalities) or (Modality.SQL_SCHEMA in present_modalities),
    )

    ev_path = settings.repo_index_file(repo_id, EVIDENCE_FILE)
    graph_path = settings.repo_index_file(repo_id, GRAPH_FILE)
    links_path = settings.repo_index_file(repo_id, LINKS_FILE)

    indexes = IndexReadiness(
        vector_index=bool(vector_index_ready),
        bm25_index=len(evidence) > 0 and ev_path.exists(),
        code_graph=graph_path.exists(),
        cross_modal_links=links_path.exists(),
        evidence_store=len(evidence) > 0 and ev_path.exists(),
    )

    dedup_limitations = list(dict.fromkeys(l.strip() for l in limitations if l and l.strip()))

    reported_failures = list(failed_files)
    if len(reported_failures) > MAX_FAILED_FILES_REPORTED:
        omitted = len(reported_failures) - MAX_FAILED_FILES_REPORTED
        reported_failures = reported_failures[:MAX_FAILED_FILES_REPORTED]
        dedup_limitations.append(
            f"Failed files list truncated to {MAX_FAILED_FILES_REPORTED} entries ({omitted} additional failures omitted)."
        )

    if len(evidence) == 0:
        status = IngestionStatus.FAILED
        error_message = "No evidence objects could be extracted from the repository."
    elif (
        not indexes.vector_index
        or visual_degraded
        or embedding_degraded
        or coverage < 0.9
    ):
        status = IngestionStatus.PARTIAL_READY
        error_message = None
        if coverage < 0.9:
            dedup_limitations.append(
                f"Parser coverage is {coverage * 100:.1f}% ({parsed_ok_count}/{max(1, included_files_count)} files)."
            )
    else:
        status = IngestionStatus.READY
        error_message = None

    return HealthCheckResult(
        status=status,
        parser_coverage_ratio=coverage,
        total_evidence_objects=len(evidence),
        total_symbols=len(graph.symbols),
        total_graph_edges=len(graph.edges),
        total_cross_modal_links=len(links),
        modalities=modalities,
        indexes=indexes,
        limitations=dedup_limitations,
        failed_files=reported_failures,
        error_message=error_message,
    )
