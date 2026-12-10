"""
FROZEN SHARED CONTRACT — Inter-agent Python Protocol interfaces & safe stub adapters.

Purpose:
- Agent 1 (Backend Core) depends ONLY on these Protocols to wire API routes.
- Agent 2 implements `IngestionPipelineProtocol` in `app.indexing.pipeline.IngestionPipeline`.
- Agent 3 implements `AgenticOrchestratorProtocol` in `app.agent.orchestrator.AgenticOrchestrator`.
- Until Agent 2 and Agent 3 branches are merged, Agent 1 can fall back to the stubs below
  so the FastAPI server boots cleanly and Swagger/UI integration can be verified immediately.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional, Protocol, runtime_checkable

from app.schemas.rag import (
    AnalyzeRequest,
    AnalyzeResponse,
    ChatRequest,
    ChatResponse,
    ConversationTurn,
    GenerateTestsRequest,
    GenerateTestsResponse,
    InvestigationType,
)
from app.schemas.repository import (
    HealthCheckResult,
    IngestionStatus,
    RepositoryManifest,
)

StatusUpdateCallback = Callable[[str, IngestionStatus, Optional[HealthCheckResult], Optional[str]], None]


@runtime_checkable
class IngestionPipelineProtocol(Protocol):
    """Implemented by Agent 2 (`backend/app/indexing/pipeline.py`)."""

    def run(
        self,
        manifest: RepositoryManifest,
        status_callback: Optional[StatusUpdateCallback] = None,
    ) -> HealthCheckResult:
        """
        Execute Partition 2 (Multimodal Preprocessing) and Partition 3
        (Knowledge Construction, Indexing, Cross-Modal Linking & Health Check)
        for an already-acquired repository manifest.
        """
        ...


@runtime_checkable
class AgenticOrchestratorProtocol(Protocol):
    """Implemented by Agent 3 (`backend/app/agent/orchestrator.py`)."""

    def run_chat(
        self,
        request: ChatRequest,
        conversation_id: str,
        history: list[ConversationTurn],
        repo_metadata: dict,
    ) -> ChatResponse:
        """Execute Partitions 4, 5, 6 for POST /api/chat."""
        ...

    def run_analysis(
        self,
        request: AnalyzeRequest,
        repo_metadata: dict,
    ) -> AnalyzeResponse:
        """Execute Partitions 4, 5, 6 for POST /api/analyze."""
        ...

    def generate_tests(
        self,
        request: GenerateTestsRequest,
        repo_metadata: dict,
    ) -> GenerateTestsResponse:
        """Execute Partitions 4, 5, 6 for POST /api/generate-tests (NEVER executes code)."""
        ...


class StubIngestionPipeline:
    """Safe placeholder used by Agent 1 only until Agent 2 merges."""

    def run(
        self,
        manifest: RepositoryManifest,
        status_callback: Optional[StatusUpdateCallback] = None,
    ) -> HealthCheckResult:
        result = HealthCheckResult(
            status=IngestionStatus.PARTIAL_READY,
            parser_coverage_ratio=0.0,
            limitations=[
                "StubIngestionPipeline active: merge agent-2/preprocessing-indexing to enable real parsing & indexing."
            ],
        )
        if status_callback:
            status_callback(manifest.repo_id, result.status, result, None)
        return result


class StubAgenticOrchestrator:
    """Safe placeholder used by Agent 1 only until Agent 3 merges."""

    def run_chat(
        self,
        request: ChatRequest,
        conversation_id: str,
        history: list[ConversationTurn],
        repo_metadata: dict,
    ) -> ChatResponse:
        return ChatResponse(
            conversation_id=conversation_id,
            repo_id=request.repo_id,
            investigation_type=InvestigationType.CODE_UNDERSTANDING,
            status="ABSTAINED",
            answer="Agentic RAG orchestrator stub active. Merge agent-3/agentic-rag-architecture to enable retrieval & reasoning.",
            limitations=["StubAgenticOrchestrator active."],
            created_at=datetime.now(timezone.utc),
        )

    def run_analysis(
        self,
        request: AnalyzeRequest,
        repo_metadata: dict,
    ) -> AnalyzeResponse:
        return AnalyzeResponse(
            repo_id=request.repo_id,
            analysis_type=request.analysis_type,
            status="ABSTAINED",
            summary="Agentic RAG orchestrator stub active. Merge agent-3/agentic-rag-architecture to enable analysis.",
            limitations=["StubAgenticOrchestrator active."],
            created_at=datetime.now(timezone.utc),
        )

    def generate_tests(
        self,
        request: GenerateTestsRequest,
        repo_metadata: dict,
    ) -> GenerateTestsResponse:
        return GenerateTestsResponse(
            repo_id=request.repo_id,
            target_path=request.target_path,
            symbol_name=request.symbol_name,
            testing_framework=request.testing_framework or "pytest",
            status="ABSTAINED",
            target_behavior_explanation="Stub active; merge agent-3/agentic-rag-architecture to generate grounded tests.",
            suggested_test_file_path=f"tests/test_suggested.py",
            full_test_code="# Stub active\n",
            limitations=["StubAgenticOrchestrator active."],
            manual_review_required=True,
            auto_executed=False,
            created_at=datetime.now(timezone.utc),
        )
