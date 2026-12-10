"""
AgenticOrchestrator implementing `app.interfaces.AgenticOrchestratorProtocol` (Agent 3, Phase 3b).

Zero-arg constructor; synchronous methods called by Agent 1's FastAPI threadpool endpoints
and by the Phase 4 evaluation runner (`agentic_rag` mode).
Strictly isolated from evaluation datasets/runners, API routes, DB sessions, and indexing modules.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agent.loop import filter_novel_calls, prepare_evidence, run_investigation_loop, run_tool_batch
from app.agent.planner import plan_analysis, plan_chat, plan_test_generation, pre_retrieve
from app.agent.prompts import SYSTEM_INSTRUCTION, build_test_generation_prompt
from app.agent.state import InvestigationState
from app.agent.verifier import (
    build_citations,
    extract_citation_tags,
    redact_secrets,
    strip_invalid_tags,
    validate_citation_map,
    verify_and_finalize,
)
from app.config import settings
from app.core.gemini_client import (
    GeminiCallError,
    GeminiUnavailableError,
    StructuredOutputError,
    gemini_client,
)
from app.retrieval.repo_loader import get_bundle
from app.retrieval.tools import ToolExecutor
from app.schemas.llm import LLMToolCall, TestSuiteDraft
from app.schemas.rag import (
    AnalyzeRequest,
    AnalyzeResponse,
    ChatRequest,
    ChatResponse,
    ConversationTurn,
    GeneratedTestCase,
    GenerateTestsRequest,
    GenerateTestsResponse,
    InvestigationType,
    ResponseStatus,
    ToolName,
)
from app.schemas.repository import RepoContext

logger = logging.getLogger(__name__)


class AgenticOrchestrator:
    """Real Agentic RAG orchestrator loaded by `app.interfaces.load_orchestrator()`."""

    def __init__(self) -> None:
        self._thread_local = threading.local()

    def _record_last_run_meta(self, retrieved_file_paths: list[str], llm_calls: int) -> None:
        self._thread_local.last_run_meta = {
            "retrieved_file_paths": retrieved_file_paths,
            "llm_calls": llm_calls,
        }

    def get_last_run_meta(self) -> dict[str, Any]:
        """Thread-local telemetry from the most recent call on this thread (for black-box callers)."""
        return dict(getattr(self._thread_local, "last_run_meta", {"retrieved_file_paths": [], "llm_calls": 0}))

    @staticmethod
    def _seed_limitations(state: InvestigationState, repo: RepoContext, bundle_limitations: list[str]) -> None:
        for lim in repo.limitations:
            state.add_limitation(lim)
        for lim in bundle_limitations:
            state.add_limitation(lim)

    # ------------------------------------------------------------------ POST /api/chat
    def run_chat(
        self,
        request: ChatRequest,
        conversation_id: str,
        history: list[ConversationTurn],
        repo: RepoContext,
    ) -> ChatResponse:
        bundle = get_bundle(repo.repo_id)
        state = InvestigationState(repo_id=repo.repo_id, query=request.query)
        self._seed_limitations(state, repo, bundle.limitations)

        # Deterministic pre-retrieval always runs first and seeds the evidence pool
        pre_query = (
            f"{request.query} {request.clarification_response}".strip()
            if request.clarification_response
            else request.query
        )
        pre_hits = pre_retrieve(bundle, pre_query, state)

        # LLM Call 1: grounded planning with top-8 pre-retrieval headers only
        plan, should_clarify = plan_chat(
            query=request.query,
            history=history,
            pre_hits=pre_hits,
            repo=repo,
            state=state,
            clarification_response=request.clarification_response,
        )
        state.investigation_type = plan.investigation_type

        if should_clarify and plan.clarification_question:
            clarif = redact_secrets(plan.clarification_question.strip())
            self._record_last_run_meta(
                retrieved_file_paths=list(dict.fromkeys(ev.file_path for ev in pre_hits)),
                llm_calls=state.usage.calls,
            )
            return ChatResponse(
                conversation_id=conversation_id,
                repo_id=repo.repo_id,
                investigation_type=plan.investigation_type,
                status=ResponseStatus.NEEDS_CLARIFICATION,
                answer=clarif,
                clarification_question=clarif,
                citations=[],
                findings=[],
                limitations=list(state.limitations),
                unsupported_claims_removed=[],
                tool_trace=list(state.tool_trace),
                budget_usage=state.to_budget_usage(),
                created_at=datetime.now(timezone.utc),
            )

        executor = ToolExecutor(bundle, repo)
        outcome = run_investigation_loop(executor, bundle, repo, plan, state)

        decision = outcome.decision
        verified = verify_and_finalize(
            query=plan.resolved_query,
            raw_answer=decision.answer_markdown if decision else "",
            claims=decision.claims if decision else [],
            findings=decision.findings if decision else [],
            citation_map=outcome.citation_map,
            repo=repo,
            state=state,
            abstained=outcome.abstained,
            degraded=outcome.degraded,
        )

        ranked_paths = list(dict.fromkeys(ev.file_path for ev in outcome.ranked_evidence))
        self._record_last_run_meta(retrieved_file_paths=ranked_paths, llm_calls=state.usage.calls)

        return ChatResponse(
            conversation_id=conversation_id,
            repo_id=repo.repo_id,
            investigation_type=plan.investigation_type,
            status=verified.status,
            answer=verified.answer_markdown,
            clarification_question=None,
            citations=verified.citations,
            findings=verified.findings,
            limitations=verified.limitations,
            unsupported_claims_removed=verified.unsupported_claims_removed,
            tool_trace=list(state.tool_trace),
            budget_usage=state.to_budget_usage(),
            created_at=datetime.now(timezone.utc),
        )

    # --------------------------------------------------------------- POST /api/analyze
    def run_analysis(self, request: AnalyzeRequest, repo: RepoContext) -> AnalyzeResponse:
        bundle = get_bundle(repo.repo_id)
        full_query = (
            f"{request.target}\n{request.additional_context}"
            if request.additional_context
            else request.target
        )
        state = InvestigationState(
            repo_id=repo.repo_id,
            query=full_query,
            investigation_type=request.analysis_type,
        )
        self._seed_limitations(state, repo, bundle.limitations)

        pre_hits = pre_retrieve(bundle, full_query, state)
        # Deterministic template (0 planner LLM calls)
        plan = plan_analysis(request, pre_hits, bundle)

        executor = ToolExecutor(bundle, repo)
        outcome = run_investigation_loop(executor, bundle, repo, plan, state)

        decision = outcome.decision
        verified = verify_and_finalize(
            query=plan.resolved_query,
            raw_answer=decision.answer_markdown if decision else "",
            claims=decision.claims if decision else [],
            findings=decision.findings if decision else [],
            citation_map=outcome.citation_map,
            repo=repo,
            state=state,
            abstained=outcome.abstained,
            degraded=outcome.degraded,
        )

        ranked_paths = list(dict.fromkeys(ev.file_path for ev in outcome.ranked_evidence))
        self._record_last_run_meta(retrieved_file_paths=ranked_paths, llm_calls=state.usage.calls)

        return AnalyzeResponse(
            repo_id=repo.repo_id,
            analysis_type=request.analysis_type,
            status=verified.status,
            summary=verified.answer_markdown,
            findings=verified.findings,
            citations=verified.citations,
            limitations=verified.limitations,
            tool_trace=list(state.tool_trace),
            budget_usage=state.to_budget_usage(),
            created_at=datetime.now(timezone.utc),
        )

    # -------------------------------------------------------- POST /api/generate-tests
    def generate_tests(self, request: GenerateTestsRequest, repo: RepoContext) -> GenerateTestsResponse:
        """NEVER executes repository code or generated tests. Always manual_review_required=True, auto_executed=False."""
        bundle = get_bundle(repo.repo_id)
        search_seed = f"{request.target_path} {request.symbol_name or ''} {request.focus_notes or ''}".strip()
        state = InvestigationState(
            repo_id=repo.repo_id,
            query=search_seed,
            investigation_type=InvestigationType.TEST_GENERATION,
        )
        self._seed_limitations(state, repo, bundle.limitations)

        pre_retrieve(bundle, search_seed, state)
        plan = plan_test_generation(request, bundle)

        executor = ToolExecutor(bundle, repo)
        state.iteration = 1
        initial_calls = filter_novel_calls(plan.tool_calls, state, limit=5)
        run_tool_batch(executor, initial_calls, state)

        # If target_path wasn't found via direct inspect_file, do a targeted BM25 search on its filename stem
        if not any(ev.file_path.endswith(request.target_path.strip()) for ev in state.evidence.values()):
            fallback_call = LLMToolCall(
                tool_name=ToolName.BM25_SEARCH,
                query=Path(request.target_path).stem,
                rationale="Fallback search for target module name",
            )
            extra = filter_novel_calls([fallback_call], state, limit=1)
            if extra:
                run_tool_batch(executor, extra, state)

        budgeted, fenced, citation_map = prepare_evidence(state, bundle, plan.resolved_query)
        valid_map = validate_citation_map(citation_map, repo.repo_id)
        valid_cids = set(valid_map.keys())
        ranked_paths = list(dict.fromkeys(ev.file_path for ev in budgeted))

        default_fw = request.testing_framework or self._infer_framework(request.target_path)
        default_test_path = self._default_test_path(request.target_path)

        if not valid_map:
            msg = f"Could not retrieve verifiable evidence for target `{request.target_path}`."
            state.add_limitation(msg)
            self._record_last_run_meta(retrieved_file_paths=ranked_paths, llm_calls=state.usage.calls)
            return GenerateTestsResponse(
                repo_id=repo.repo_id,
                target_path=request.target_path,
                symbol_name=request.symbol_name,
                testing_framework=default_fw,
                status=ResponseStatus.ABSTAINED,
                target_behavior_explanation=msg,
                suggested_test_file_path=default_test_path,
                full_test_code="# Insufficient repository evidence to generate unit tests.\n",
                test_cases=[],
                citations=[],
                limitations=list(state.limitations),
                tool_trace=list(state.tool_trace),
                budget_usage=state.to_budget_usage(),
                manual_review_required=True,
                auto_executed=False,
                created_at=datetime.now(timezone.utc),
            )

        prompt = build_test_generation_prompt(request, fenced, repo)
        try:
            res = gemini_client.generate_structured(
                prompt,
                TestSuiteDraft,
                system_instruction=SYSTEM_INSTRUCTION,
                model=settings.gemini_reasoning_model,
                thinking_level=settings.gemini_reasoning_thinking_level,
            )
            state.usage.add(res.usage)
            draft = res.parsed
        except GeminiUnavailableError:
            raise
        except (GeminiCallError, StructuredOutputError) as exc:
            logger.warning("Test generation LLM call failed: %s", exc)
            state.add_limitation(f"Test generation failed due to Gemini error: {exc}")
            self._record_last_run_meta(retrieved_file_paths=ranked_paths, llm_calls=state.usage.calls)
            return GenerateTestsResponse(
                repo_id=repo.repo_id,
                target_path=request.target_path,
                symbol_name=request.symbol_name,
                testing_framework=default_fw,
                status=ResponseStatus.ABSTAINED,
                target_behavior_explanation=f"Unable to generate tests due to model error: {exc}",
                suggested_test_file_path=default_test_path,
                full_test_code="# Test generation failed; please retry.\n",
                test_cases=[],
                citations=[],
                limitations=list(state.limitations),
                tool_trace=list(state.tool_trace),
                budget_usage=state.to_budget_usage(),
                manual_review_required=True,
                auto_executed=False,
                created_at=datetime.now(timezone.utc),
            )

        for lim in draft.limitations:
            state.add_limitation(lim)

        explanation, stripped = strip_invalid_tags(draft.target_behavior_explanation, valid_cids)
        if stripped:
            state.add_limitation(f"Stripped invalid citation tag(s): {', '.join(stripped)}.")

        used_cids = extract_citation_tags(explanation)
        for cid in draft.citation_ids:
            norm = cid.strip().lstrip("[").rstrip("]")
            if norm in valid_cids and norm not in used_cids:
                used_cids.append(norm)

        # Ensure explanation cites at least one verified tag if model placed tags only in citation_ids
        if used_cids and not extract_citation_tags(explanation):
            explanation = f"{explanation} [{used_cids[0]}]"

        citations = build_citations(used_cids, valid_map)
        cases = [
            GeneratedTestCase(
                name=tc.name,
                description=redact_secrets(tc.description),
                test_type=tc.test_type,
                code=redact_secrets(tc.code),
            )
            for tc in draft.test_cases
        ]

        if not citations:
            status = ResponseStatus.PARTIAL
            state.add_limitation("Generated test explanation had no verified citations.")
        elif stripped:
            status = ResponseStatus.PARTIAL
        else:
            status = ResponseStatus.COMPLETE

        self._record_last_run_meta(retrieved_file_paths=ranked_paths, llm_calls=state.usage.calls)

        return GenerateTestsResponse(
            repo_id=repo.repo_id,
            target_path=request.target_path,
            symbol_name=request.symbol_name,
            testing_framework=draft.testing_framework or default_fw,
            status=status,
            target_behavior_explanation=redact_secrets(explanation),
            suggested_test_file_path=draft.suggested_test_file_path or default_test_path,
            full_test_code=redact_secrets(draft.full_test_code),
            test_cases=cases,
            citations=citations,
            limitations=[redact_secrets(lim) for lim in state.limitations],
            tool_trace=list(state.tool_trace),
            budget_usage=state.to_budget_usage(),
            manual_review_required=True,
            auto_executed=False,
            created_at=datetime.now(timezone.utc),
        )

    @staticmethod
    def _infer_framework(target_path: str) -> str:
        ext = Path(target_path).suffix.lower()
        if ext in {".ts", ".tsx", ".js", ".jsx", ".mjs"}:
            return "jest"
        if ext == ".go":
            return "go test"
        if ext == ".java":
            return "junit"
        return "pytest"

    @staticmethod
    def _default_test_path(target_path: str) -> str:
        p = Path(target_path)
        ext = p.suffix.lower() or ".py"
        if ext in {".ts", ".tsx", ".js", ".jsx"}:
            return f"tests/{p.stem}.test{ext}"
        return f"tests/test_{p.stem}{ext}"
