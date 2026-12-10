"""
Bounded iterative investigation loop (Agent 3, Phase 3b).

Per iteration:
  1. Execute planned / follow-up tools (up to 4 concurrent calls via ThreadPoolExecutor;
     non-visual tools execute before `visual_inspect` so vision sees the freshest code context).
  2. Fuse -> 1-hop graph/cross-modal expand -> deduplicate -> optional rerank -> budget -> fence.
  3. One `AgentStepDecision` LLM call (`answer` | `continue` | `abstain`).
     On the last allowed iteration, the prompt forbids `continue`.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.agent.prompts import SYSTEM_INSTRUCTION, build_step_prompt
from app.agent.state import InvestigationState
from app.config import settings
from app.core.gemini_client import (
    GeminiCallError,
    GeminiUnavailableError,
    StructuredOutputError,
    gemini_client,
)
from app.retrieval.fusion import (
    deduplicate,
    expand_neighbors,
    fence_evidence,
    reciprocal_rank_fusion,
    rerank,
    select_within_budget,
)
from app.retrieval.repo_loader import RepoIndexBundle
from app.retrieval.tools import ToolExecutor, canonical_call_signature
from app.schemas.evidence import EvidenceObject
from app.schemas.llm import AgentStepDecision, InvestigationPlan, LLMToolCall
from app.schemas.rag import ToolName
from app.schemas.repository import RepoContext

logger = logging.getLogger(__name__)

_MAX_PARALLEL_TOOLS = 4
_MAX_FOLLOWUP_TOOLS = 4


@dataclass
class LoopOutcome:
    decision: Optional[AgentStepDecision] = None
    ranked_evidence: list[EvidenceObject] = field(default_factory=list)
    citation_map: dict[str, EvidenceObject] = field(default_factory=dict)
    fenced_evidence: str = ""
    abstained: bool = False
    degraded: bool = False


def filter_novel_calls(
    calls: Sequence[LLMToolCall],
    state: InvestigationState,
    limit: int = _MAX_FOLLOWUP_TOOLS,
) -> list[LLMToolCall]:
    """Drop calls already executed in this investigation or duplicated within the same batch."""
    novel: list[LLMToolCall] = []
    seen_batch: set[str] = set()
    for call in calls:
        sig = canonical_call_signature(call)
        if sig in state.executed_signatures or sig in seen_batch:
            continue
        seen_batch.add(sig)
        novel.append(call)
        if len(novel) >= limit:
            break
    return novel


def _execute_parallel_group(
    executor: ToolExecutor,
    calls: Sequence[LLMToolCall],
    state: InvestigationState,
) -> list[list[EvidenceObject]]:
    if not calls:
        return []
    if len(calls) == 1:
        return [executor.execute(calls[0], state)]

    workers = min(_MAX_PARALLEL_TOOLS, len(calls))
    batches: list[tuple[int, list[EvidenceObject]]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(executor.execute, call, state): idx
            for idx, call in enumerate(calls)
        }
        for fut in as_completed(future_map):
            idx = future_map[fut]
            # Let GeminiUnavailableError propagate directly
            res = fut.result()
            batches.append((idx, res))

    batches.sort(key=lambda pair: pair[0])
    return [b for _, b in batches]


def run_tool_batch(
    executor: ToolExecutor,
    calls: Sequence[LLMToolCall],
    state: InvestigationState,
) -> int:
    """
    Execute a batch of planned tool calls in parallel (<= 4 workers).
    Non-visual tools run before `visual_inspect` so visual inspection receives the latest code context.
    Returns the number of newly added unique evidence objects.
    """
    if not calls:
        return 0

    non_visual = [c for c in calls if c.tool_name != ToolName.VISUAL_INSPECT]
    visual = [c for c in calls if c.tool_name == ToolName.VISUAL_INSPECT]

    new_total = 0
    for batch in _execute_parallel_group(executor, non_visual, state):
        new_total += state.add_evidence_batch(batch)

    if visual:
        for batch in _execute_parallel_group(executor, visual, state):
            new_total += state.add_evidence_batch(batch)

    return new_total


def prepare_evidence(
    state: InvestigationState,
    bundle: RepoIndexBundle,
    query: str,
) -> tuple[list[EvidenceObject], str, dict[str, EvidenceObject]]:
    """Fuse -> 1-hop expand -> deduplicate -> optional rerank -> budget -> fence."""
    if not state.evidence_lists:
        return [], "", {}

    fused_scored = reciprocal_rank_fusion(state.evidence_lists, k=settings.retrieval_rrf_k)
    fused = [ev for ev, _score in fused_scored]
    expanded = expand_neighbors(fused, bundle, max_extra=4)
    deduped = deduplicate(expanded)
    reranked = rerank(query, deduped, usage_out=state.usage)
    budgeted = select_within_budget(reranked, max_tokens=settings.agent_max_evidence_tokens)
    fenced, citation_map = fence_evidence(budgeted, bundle=bundle)
    return budgeted, fenced, citation_map


def _invoke_step_decision(
    plan: InvestigationPlan,
    fenced_evidence: str,
    repo: RepoContext,
    state: InvestigationState,
    is_last: bool,
) -> AgentStepDecision:
    prompt = build_step_prompt(
        query=plan.resolved_query,
        investigation_type=state.investigation_type,
        fenced_evidence=fenced_evidence,
        repo=repo,
        iteration=state.iteration,
        max_iterations=settings.agent_max_iterations,
        tool_calls_remaining=max(0, settings.agent_max_tool_calls - state.tool_calls_used),
        visual_calls_remaining=max(0, settings.agent_max_visual_calls - state.visual_calls_used),
        required_evidence=state.required_evidence,
        reasoning_notes=state.reasoning_notes,
        is_last_iteration=is_last,
    )
    res = gemini_client.generate_structured(
        prompt,
        AgentStepDecision,
        system_instruction=SYSTEM_INSTRUCTION,
        model=settings.gemini_reasoning_model,
        thinking_level=settings.gemini_reasoning_thinking_level,
    )
    state.usage.add(res.usage)
    return res.parsed


def run_investigation_loop(
    executor: ToolExecutor,
    bundle: RepoIndexBundle,
    repo: RepoContext,
    plan: InvestigationPlan,
    state: InvestigationState,
) -> LoopOutcome:
    """
    Run the bounded iterative agentic retrieval & reasoning loop.
    Lets `GeminiUnavailableError` propagate; catches `GeminiCallError`/`StructuredOutputError` and degrades.
    """
    state.investigation_type = plan.investigation_type
    state.required_evidence = list(plan.required_evidence)

    pending_calls = filter_novel_calls(plan.tool_calls, state, limit=5)
    last_decision: Optional[AgentStepDecision] = None
    last_ranked: list[EvidenceObject] = []
    last_cmap: dict[str, EvidenceObject] = {}
    last_fenced = ""
    degraded = False

    while True:
        can_go, stop_reason = state.can_continue()
        if not can_go:
            if stop_reason:
                state.add_limitation(stop_reason)
            break

        state.iteration += 1
        new_count = run_tool_batch(executor, pending_calls, state)
        # On iteration 1, treat pre-retrieval evidence as progress even if planned tools returned duplicates.
        state.last_new_evidence_count = new_count if state.iteration > 1 else max(new_count, len(state.evidence))
        pending_calls = []

        budgeted, fenced, citation_map = prepare_evidence(state, bundle, plan.resolved_query)
        last_ranked, last_fenced, last_cmap = budgeted, fenced, citation_map

        is_last = state.is_last_allowed_iteration()
        try:
            decision = _invoke_step_decision(plan, fenced, repo, state, is_last=is_last)
        except GeminiUnavailableError:
            raise
        except (GeminiCallError, StructuredOutputError) as exc:
            logger.warning("Step decision failed on iteration %d: %s", state.iteration, exc)
            state.add_limitation(f"Reasoning step failed on iteration {state.iteration}: {exc}")
            degraded = True
            break

        last_decision = decision
        if decision.reasoning_summary.strip():
            state.reasoning_notes.append(f"Iter {state.iteration}: {decision.reasoning_summary.strip()[:300]}")
        for lim in decision.limitations:
            state.add_limitation(lim)

        if decision.decision == "answer":
            return LoopOutcome(
                decision=decision,
                ranked_evidence=last_ranked,
                citation_map=last_cmap,
                fenced_evidence=last_fenced,
                abstained=False,
                degraded=degraded,
            )

        if decision.decision == "abstain":
            return LoopOutcome(
                decision=decision,
                ranked_evidence=last_ranked,
                citation_map=last_cmap,
                fenced_evidence=last_fenced,
                abstained=True,
                degraded=degraded,
            )

        # decision == "continue"
        if is_last:
            state.budget_hit = True
            state.add_limitation("Model requested additional retrieval on the final allowed iteration.")
            break

        novel_calls = filter_novel_calls(decision.next_tool_calls, state, limit=_MAX_FOLLOWUP_TOOLS)
        if not novel_calls:
            state.add_limitation("Follow-up tool calls were empty or duplicates; finalizing with collected evidence.")
            # If we still have budget/time left, perform one forced-finalization step call so we return a real answer
            if not state.timeout_hit and state.elapsed_seconds() < settings.agent_timeout_seconds:
                try:
                    final_dec = _invoke_step_decision(plan, last_fenced, repo, state, is_last=True)
                    last_decision = final_dec
                    for lim in final_dec.limitations:
                        state.add_limitation(lim)
                    return LoopOutcome(
                        decision=final_dec,
                        ranked_evidence=last_ranked,
                        citation_map=last_cmap,
                        fenced_evidence=last_fenced,
                        abstained=(final_dec.decision == "abstain"),
                        degraded=degraded,
                    )
                except GeminiUnavailableError:
                    raise
                except (GeminiCallError, StructuredOutputError) as exc:
                    state.add_limitation(f"Final synthesis step failed: {exc}")
                    degraded = True
            break

        pending_calls = novel_calls

    # Loop exited without a terminal 'answer'/'abstain' decision (budget, timeout, or LLM error).
    if last_decision is not None and last_decision.decision == "continue" and not last_decision.answer_markdown.strip():
        if not degraded and not state.timeout_hit and state.elapsed_seconds() < settings.agent_timeout_seconds:
            try:
                final_dec = _invoke_step_decision(plan, last_fenced, repo, state, is_last=True)
                last_decision = final_dec
                for lim in final_dec.limitations:
                    state.add_limitation(lim)
                return LoopOutcome(
                    decision=final_dec,
                    ranked_evidence=last_ranked,
                    citation_map=last_cmap,
                    fenced_evidence=last_fenced,
                    abstained=(final_dec.decision == "abstain"),
                    degraded=True,
                )
            except GeminiUnavailableError:
                raise
            except (GeminiCallError, StructuredOutputError) as exc:
                state.add_limitation(f"Final fallback synthesis failed: {exc}")
                degraded = True

    abstained = last_decision is None or last_decision.decision == "abstain" or not (
        last_decision.answer_markdown or ""
    ).strip()
    return LoopOutcome(
        decision=last_decision,
        ranked_evidence=last_ranked,
        citation_map=last_cmap,
        fenced_evidence=last_fenced,
        abstained=abstained,
        degraded=True,
    )
