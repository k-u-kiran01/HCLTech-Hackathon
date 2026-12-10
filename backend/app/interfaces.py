"""
SHARED CONTRACT (owner: Integration Lead) — inter-agent Protocols, loaders and safe stubs.

- Agent 2 implements IngestionPipelineProtocol in `app.indexing.pipeline.IngestionPipeline` (zero-arg constructor).
- Agent 3 implements AgenticOrchestratorProtocol in `app.agent.orchestrator.AgenticOrchestrator` (zero-arg constructor).
- Agent 1 obtains them ONLY via `load_ingestion_pipeline()` / `load_orchestrator()` below.
  Stubs are used ONLY when the implementing module does not exist yet (branch not merged).
  Any other import error (bug, missing dependency) is re-raised so it cannot hide behind a stub.

All protocol methods are SYNCHRONOUS and may block for tens of seconds: Agent 1 calls them from
worker threads (sync `def` endpoints or `asyncio.to_thread`), never directly on the event loop.
"""

from __future__ import annotations

import importlib
import logging
from datetime import datetime, timezone
from functools import lru_cache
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
    ResponseStatus,
)
from app.schemas.repository import HealthCheckResult, IngestionStatus, RepoContext, RepositoryManifest

logger = logging.getLogger(__name__)

# (repo_id, status, health_or_None, message_or_None). Called from the ingestion worker thread.
# Agent 1's implementation persists to SQLite with its OWN short-lived Session (thread-safe) and must never raise.
StatusUpdateCallback = Callable[[str, IngestionStatus, Optional[HealthCheckResult], Optional[str]], None]


@runtime_checkable
class IngestionPipelineProtocol(Protocol):
    def run(
        self,
        manifest: RepositoryManifest,
        status_callback: Optional[StatusUpdateCallback] = None,
    ) -> HealthCheckResult:
        """
        Partitions 2 & 3 for an already-acquired repository (files under settings.repo_source_dir).
        Must call status_callback(PREPROCESSING) then (INDEXING) and return the final HealthCheckResult
        (READY | PARTIAL_READY | FAILED). Must NOT raise for per-file or per-component failures;
        it may raise only for programming errors (Agent 1 then records FAILED).
        """
        ...


@runtime_checkable
class AgenticOrchestratorProtocol(Protocol):
    def run_chat(
        self,
        request: ChatRequest,
        conversation_id: str,
        history: list[ConversationTurn],
        repo: RepoContext,
    ) -> ChatResponse: ...

    def run_analysis(self, request: AnalyzeRequest, repo: RepoContext) -> AnalyzeResponse: ...

    def generate_tests(self, request: GenerateTestsRequest, repo: RepoContext) -> GenerateTestsResponse:
        """NEVER executes code. Always manual_review_required=True, auto_executed=False."""
        ...


# ---------------------------------------------------------------------------------------------- stubs
class StubIngestionPipeline:
    """Used only until agent-2 is merged."""

    def run(
        self,
        manifest: RepositoryManifest,
        status_callback: Optional[StatusUpdateCallback] = None,
    ) -> HealthCheckResult:
        result = HealthCheckResult(
            status=IngestionStatus.PARTIAL_READY,
            limitations=["StubIngestionPipeline active: agent-2 (preprocessing/indexing) not merged."],
        )
        if status_callback:
            status_callback(manifest.repo_id, result.status, result, "stub pipeline")
        return result


class StubAgenticOrchestrator:
    """Used only until agent-3 is merged. Returns schema-valid ABSTAINED responses."""

    _NOTE = "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged."

    def run_chat(self, request, conversation_id, history, repo) -> ChatResponse:
        return ChatResponse(
            conversation_id=conversation_id,
            repo_id=request.repo_id,
            investigation_type=InvestigationType.CODE_UNDERSTANDING,
            status=ResponseStatus.ABSTAINED,
            answer=self._NOTE,
            limitations=[self._NOTE],
            created_at=datetime.now(timezone.utc),
        )

    def run_analysis(self, request, repo) -> AnalyzeResponse:
        return AnalyzeResponse(
            repo_id=request.repo_id,
            analysis_type=request.analysis_type,
            status=ResponseStatus.ABSTAINED,
            summary=self._NOTE,
            limitations=[self._NOTE],
            created_at=datetime.now(timezone.utc),
        )

    def generate_tests(self, request, repo) -> GenerateTestsResponse:
        return GenerateTestsResponse(
            repo_id=request.repo_id,
            target_path=request.target_path,
            symbol_name=request.symbol_name,
            testing_framework=request.testing_framework or "pytest",
            status=ResponseStatus.ABSTAINED,
            target_behavior_explanation=self._NOTE,
            suggested_test_file_path="tests/test_suggested.py",
            full_test_code="# stub: no tests generated\n",
            limitations=[self._NOTE],
            manual_review_required=True,
            auto_executed=False,
            created_at=datetime.now(timezone.utc),
        )


# -------------------------------------------------------------------------------------------- loaders
COMPONENT_STATUS: dict[str, str] = {}  # exposed by GET /api/health: {"ingestion": "real"|"stub", "orchestrator": ...}


def _load(module_name: str, class_name: str, stub_cls: type, component: str):
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        # Fall back ONLY if the implementing module/package itself is absent (branch not merged yet).
        if exc.name and (module_name == exc.name or module_name.startswith(exc.name + ".")):
            logger.warning("%s not found -> using %s", module_name, stub_cls.__name__)
            COMPONENT_STATUS[component] = "stub"
            return stub_cls()
        raise
    instance = getattr(module, class_name)()
    COMPONENT_STATUS[component] = "real"
    return instance


@lru_cache(maxsize=1)
def load_ingestion_pipeline() -> IngestionPipelineProtocol:
    return _load("app.indexing.pipeline", "IngestionPipeline", StubIngestionPipeline, "ingestion")


@lru_cache(maxsize=1)
def load_orchestrator() -> AgenticOrchestratorProtocol:
    return _load("app.agent.orchestrator", "AgenticOrchestrator", StubAgenticOrchestrator, "orchestrator")
