"""
Grounded investigation planner (Agent 3, Phase 3a).

- Deterministic pre-retrieval (`hybrid_search`) always runs first and feeds the evidence pool.
- `/api/chat`: ONE `InvestigationPlan` LLM call given the query, recent history, and *headers only*
  (id, path, lines/page, symbols, modality — never raw content) of the top-8 pre-retrieval hits.
- `/api/analyze` & `/api/generate-tests`: deterministic plan templates (0 planner LLM calls).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional, Sequence

from app.agent.prompts import SYSTEM_INSTRUCTION, build_planner_prompt
from app.agent.state import InvestigationState
from app.config import settings
from app.core.gemini_client import (
    GeminiCallError,
    GeminiUnavailableError,
    StructuredOutputError,
    gemini_client,
)
from app.core.storage import UnsafePathError, normalize_rel_path
from app.retrieval.repo_loader import RepoIndexBundle
from app.retrieval.search import hybrid_search
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.llm import InvestigationPlan, LLMToolCall
from app.schemas.rag import (
    AnalyzeRequest,
    ConversationTurn,
    GenerateTestsRequest,
    InvestigationType,
    ToolName,
)
from app.schemas.repository import RepoContext

logger = logging.getLogger(__name__)

_PATH_LIKE_RE = re.compile(
    r"(?P<path>(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8})"
)
_IMAGE_PATH_RE = re.compile(
    r"(?P<path>(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:png|jpe?g|webp|svg|pdf))",
    re.IGNORECASE,
)
_TRACEBACK_FILE_RE = re.compile(r'File\s+"([^"]+)"(?:,\s*line\s+(\d+))?')
_CLARIFICATION_MARKERS = (
    "could you clarify",
    "please clarify",
    "which specific",
    "do you mean",
    "can you specify",
)


def pre_retrieve(
    bundle: RepoIndexBundle,
    query: str,
    state: InvestigationState,
    k: Optional[int] = None,
) -> list[EvidenceObject]:
    """Deterministic hybrid pre-retrieval whose hits always seed the investigation evidence pool."""
    top_k = k if k is not None else settings.retrieval_final_top_k
    hits = hybrid_search(bundle, query, k=top_k, limitations_out=state.limitations)
    items = [ev for ev, _score in hits]
    if items:
        state.add_evidence_batch(items)
    return items


def format_pre_retrieval_headers(items: Sequence[EvidenceObject], limit: int = 8) -> str:
    """
    Format ONLY metadata headers (never content) of top pre-retrieval hits so the planner
    grounds entities to real repository paths and symbols without untrusted content exposure.
    """
    if not items:
        return "(no pre-retrieval hits)"
    lines: list[str] = []
    for idx, ev in enumerate(items[:limit], start=1):
        loc = ""
        if ev.start_line is not None and ev.end_line is not None:
            loc = f" lines={ev.start_line}-{ev.end_line}"
        elif ev.page_number is not None:
            loc = f" page={ev.page_number}"
        syms = f" symbols=[{', '.join(ev.symbol_names[:6])}]" if ev.symbol_names else ""
        art = f" artifact_ref={ev.artifact_ref}" if ev.artifact_ref else ""
        lines.append(
            f"{idx}. id={ev.evidence_id} modality={ev.modality.value} path={ev.file_path}{loc}{syms}{art}"
        )
    return "\n".join(lines)


def _previous_assistant_was_clarification(history: Sequence[ConversationTurn]) -> bool:
    for turn in reversed(history):
        if turn.role == "assistant":
            low = (turn.content or "").strip().lower()
            if not low:
                return False
            if any(m in low for m in _CLARIFICATION_MARKERS):
                return True
            if low.endswith("?") and len(low) < 280 and "[e" not in low:
                return True
            return False
    return False


def _fallback_chat_plan(query: str, pre_hits: Sequence[EvidenceObject]) -> InvestigationPlan:
    calls: list[LLMToolCall] = [
        LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=query, rationale="Fallback lexical search"),
    ]
    if pre_hits:
        top = pre_hits[0]
        if top.symbol_names:
            calls.append(
                LLMToolCall(
                    tool_name=ToolName.SYMBOL_LOOKUP,
                    query=top.symbol_names[0],
                    rationale="Inspect top matched symbol",
                )
            )
        elif top.modality != Modality.IMAGE:
            calls.append(
                LLMToolCall(
                    tool_name=ToolName.INSPECT_FILE,
                    file_path=top.file_path,
                    start_line=top.start_line or 1,
                    end_line=(top.start_line or 1) + 120,
                    rationale="Inspect top matched file",
                )
            )
    return InvestigationPlan(
        resolved_query=query,
        investigation_type=InvestigationType.CODE_UNDERSTANDING,
        extracted_entities=[],
        needs_clarification=False,
        required_evidence=["Relevant repository evidence answering the user query"],
        tool_calls=calls[:5],
    )


def plan_chat(
    query: str,
    history: Sequence[ConversationTurn],
    pre_hits: Sequence[EvidenceObject],
    repo: RepoContext,
    state: InvestigationState,
    clarification_response: Optional[str] = None,
) -> tuple[InvestigationPlan, bool]:
    """
    Build a grounded `InvestigationPlan` for `/api/chat`.
    Returns `(plan, should_ask_clarification)`.
    Lets `GeminiUnavailableError` propagate; degrades to deterministic fallback on `GeminiCallError`/`StructuredOutputError`.
    """
    headers = format_pre_retrieval_headers(pre_hits, limit=8)
    prompt = build_planner_prompt(
        query=query,
        history=history,
        pre_retrieval_headers=headers,
        repo=repo,
        clarification_response=clarification_response,
    )

    try:
        res = gemini_client.generate_structured(
            prompt,
            InvestigationPlan,
            system_instruction=SYSTEM_INSTRUCTION,
            model=settings.gemini_reasoning_model,
            thinking_level=settings.gemini_reasoning_thinking_level,
        )
        state.usage.add(res.usage)
        plan = res.parsed
    except GeminiUnavailableError:
        raise
    except (GeminiCallError, StructuredOutputError) as exc:
        logger.warning("Planner call failed (%s); falling back to deterministic plan.", exc)
        state.add_limitation(f"Planner LLM call failed ({exc}); used deterministic retrieval plan.")
        plan = _fallback_chat_plan(query, pre_hits)

    # Cap initial planned tool calls to 5 per schema guidance
    if len(plan.tool_calls) > 5:
        plan.tool_calls = plan.tool_calls[:5]

    if clarification_response and clarification_response.strip():
        if clarification_response.strip().lower() not in plan.resolved_query.lower():
            plan.resolved_query = f"{plan.resolved_query} (Clarification: {clarification_response.strip()})"

    should_clarify = bool(
        plan.needs_clarification
        and (plan.clarification_question or "").strip()
        and not (clarification_response and clarification_response.strip())
        and not _previous_assistant_was_clarification(history)
    )
    if not should_clarify:
        plan.needs_clarification = False

    return plan, should_clarify


def _looks_like_repo_path(bundle: RepoIndexBundle, raw: str) -> Optional[str]:
    cand = (raw or "").strip().strip("`'\"()")
    if not cand:
        return None
    try:
        norm = normalize_rel_path(cand)
    except UnsafePathError:
        return None
    if norm in bundle.file_to_evidence or norm.lower() in bundle.file_to_evidence_lower:
        return norm
    # Also match unique suffix
    low = norm.lower()
    for fp in bundle.file_to_evidence:
        if fp.lower().endswith(low):
            return fp
    # Could be a directory prefix
    prefix = norm.rstrip("/") + "/"
    if any(fp.startswith(prefix) for fp in bundle.file_to_evidence):
        return norm.rstrip("/")
    return None


def _extract_paths(text: str, bundle: RepoIndexBundle) -> list[str]:
    found: list[str] = []
    for m in _PATH_LIKE_RE.finditer(text or ""):
        resolved = _looks_like_repo_path(bundle, m.group("path"))
        if resolved and resolved not in found:
            found.append(resolved)
    return found


def _extract_visual_paths(text: str, pre_hits: Sequence[EvidenceObject], bundle: RepoIndexBundle) -> list[str]:
    found: list[str] = []
    for m in _IMAGE_PATH_RE.finditer(text or ""):
        raw = m.group("path")
        resolved = _looks_like_repo_path(bundle, raw) or raw.replace("\\", "/")
        if resolved not in found:
            found.append(resolved)
    if not found:
        for ev in pre_hits:
            if ev.modality == Modality.IMAGE or (ev.artifact_ref and ev.modality == Modality.PDF):
                p = ev.artifact_ref or ev.file_path
                if p not in found:
                    found.append(p)
                if len(found) >= 2:
                    break
    if not found:
        # Fallback: check any IMAGE evidence in the bundle
        for ev in bundle.evidence.values():
            if ev.modality == Modality.IMAGE:
                p = ev.artifact_ref or ev.file_path
                if p not in found:
                    found.append(p)
                if len(found) >= 2:
                    break
    return found


def plan_analysis(
    request: AnalyzeRequest,
    pre_hits: Sequence[EvidenceObject],
    bundle: RepoIndexBundle,
) -> InvestigationPlan:
    """Deterministic plan template for `/api/analyze` (0 LLM planner calls)."""
    target = request.target.strip()
    extra = (request.additional_context or "").strip()
    full_query = f"{target}\n\nAdditional context: {extra}" if extra else target
    atype = request.analysis_type

    tool_calls: list[LLMToolCall] = []
    req_evidence: list[str] = []
    entities: list[str] = [target[:160]]

    if atype == InvestigationType.CODE_UNDERSTANDING:
        req_evidence = [
            "Entry point / symbol definition",
            "Step-by-step call flow across modules",
            "Underlying source code lines",
        ]
        tool_calls.append(LLMToolCall(tool_name=ToolName.SYMBOL_LOOKUP, query=target, rationale="Locate target symbol/route"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.GRAPH_TRAVERSE, query=target, direction="forward", rationale="Trace downstream execution flow"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=target, rationale="Find exact occurrences of target"))
        for fp in _extract_paths(full_query, bundle)[:2]:
            tool_calls.append(LLMToolCall(tool_name=ToolName.INSPECT_FILE, file_path=fp, start_line=1, end_line=200, rationale="Inspect referenced file"))

    elif atype == InvestigationType.IMPACT_ANALYSIS:
        req_evidence = [
            "Target symbol or module definition",
            "Direct (1-hop) callers and importers",
            "Transitive (2-hop) dependents and unresolved edges",
        ]
        tool_calls.append(LLMToolCall(tool_name=ToolName.SYMBOL_LOOKUP, query=target, rationale="Locate target definition"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.GRAPH_TRAVERSE, query=target, direction="reverse", rationale="Find direct and transitive dependents"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.GRAPH_TRAVERSE, query=target, direction="forward", rationale="Inspect outgoing dependencies"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=target, rationale="Find lexical references not captured statically"))
        path_match = _looks_like_repo_path(bundle, target)
        if path_match and path_match in bundle.file_to_evidence:
            tool_calls.append(LLMToolCall(tool_name=ToolName.INSPECT_FILE, file_path=path_match, start_line=1, end_line=200, rationale="Inspect target file"))

    elif atype == InvestigationType.ROOT_CAUSE_ANALYSIS:
        req_evidence = [
            "Matching log or test failure records",
            "Stack trace frames mapped to source lines",
            "Root cause hypothesis with confidence level",
        ]
        tool_calls.append(LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=target, modality=Modality.LOG, rationale="Match error in logs"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=target, rationale="Find referenced error/symbols in code"))
        tool_calls.append(LLMToolCall(tool_name=ToolName.CROSS_MODAL_LINKS, query=target, rationale="Check log-to-code cross-modal links"))
        for m in _TRACEBACK_FILE_RE.finditer(full_query):
            fp = _looks_like_repo_path(bundle, m.group(1))
            ln = int(m.group(2)) if m.group(2) else 1
            if fp:
                tool_calls.append(
                    LLMToolCall(
                        tool_name=ToolName.INSPECT_FILE,
                        file_path=fp,
                        start_line=max(1, ln - 25),
                        end_line=ln + 45,
                        rationale=f"Inspect stack frame {fp}:{ln}",
                    )
                )
                break
        if len(tool_calls) < 4:
            for fp in _extract_paths(full_query, bundle)[:1]:
                tool_calls.append(LLMToolCall(tool_name=ToolName.INSPECT_FILE, file_path=fp, start_line=1, end_line=200, rationale="Inspect mentioned file"))

    elif atype == InvestigationType.SECURITY_ANALYSIS:
        req_evidence = [
            "Deterministic static security scan findings",
            "Surrounding source code verifying each finding",
            "Auth/permission/config context for the target scope",
        ]
        prefix = _looks_like_repo_path(bundle, target)
        if not prefix:
            extracted = _extract_paths(full_query, bundle)
            prefix = extracted[0] if extracted else None
        tool_calls.append(
            LLMToolCall(
                tool_name=ToolName.STATIC_SECURITY_SCAN,
                file_path=prefix,
                rationale="Run deterministic static security rules",
            )
        )
        tool_calls.append(LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=target, rationale="Search target security context"))
        if prefix and prefix in bundle.file_to_evidence:
            tool_calls.append(LLMToolCall(tool_name=ToolName.INSPECT_FILE, file_path=prefix, start_line=1, end_line=200, rationale="Inspect target file directly"))
        elif pre_hits:
            top_code = next((ev for ev in pre_hits if ev.modality in {Modality.CODE, Modality.CONFIG}), None)
            if top_code:
                tool_calls.append(
                    LLMToolCall(
                        tool_name=ToolName.INSPECT_FILE,
                        file_path=top_code.file_path,
                        start_line=top_code.start_line or 1,
                        end_line=(top_code.start_line or 1) + 150,
                        rationale="Inspect top code/config hit",
                    )
                )

    elif atype == InvestigationType.MULTIMODAL_ANALYSIS:
        req_evidence = [
            "Direct visual inspection of the diagram/screenshot",
            "Cross-modal links between visual entities and code",
            "Concrete code implementations verifying matches and mismatches",
        ]
        visuals = _extract_visual_paths(full_query, pre_hits, bundle)
        entities.extend(visuals)
        for vp in visuals[:1]:
            tool_calls.append(
                LLMToolCall(
                    tool_name=ToolName.CROSS_MODAL_LINKS,
                    file_path=vp,
                    rationale=f"Retrieve cross-modal links for {vp}",
                )
            )
            tool_calls.append(
                LLMToolCall(
                    tool_name=ToolName.VISUAL_INSPECT,
                    file_path=vp,
                    query=full_query,
                    rationale=f"Inspect original visual artifact {vp} against code context",
                )
            )
        tool_calls.append(LLMToolCall(tool_name=ToolName.BM25_SEARCH, query=target, modality=Modality.CODE, rationale="Locate code modules matching diagram concepts"))
        for fp in _extract_paths(full_query, bundle):
            if fp not in visuals:
                tool_calls.append(LLMToolCall(tool_name=ToolName.INSPECT_FILE, file_path=fp, start_line=1, end_line=200, rationale="Inspect referenced code file"))
                break

    return InvestigationPlan(
        resolved_query=full_query,
        investigation_type=atype,
        extracted_entities=entities,
        needs_clarification=False,
        required_evidence=req_evidence,
        tool_calls=tool_calls[:5],
    )


def plan_test_generation(
    request: GenerateTestsRequest,
    bundle: RepoIndexBundle,
) -> InvestigationPlan:
    """Deterministic plan template for `/api/generate-tests` (0 LLM planner calls)."""
    target_path = request.target_path.strip()
    symbol = (request.symbol_name or "").strip()
    stem = Path(target_path).stem

    tool_calls: list[LLMToolCall] = []
    if symbol:
        tool_calls.append(
            LLMToolCall(
                tool_name=ToolName.SYMBOL_LOOKUP,
                query=symbol,
                rationale=f"Find definition of symbol {symbol}",
            )
        )

    tool_calls.append(
        LLMToolCall(
            tool_name=ToolName.INSPECT_FILE,
            file_path=target_path,
            start_line=1,
            end_line=200,
            rationale=f"Inspect target file {target_path}",
        )
    )
    tool_calls.append(
        LLMToolCall(
            tool_name=ToolName.BM25_SEARCH,
            query=f"test {symbol or stem}",
            rationale="Find existing test patterns and fixtures in repository",
        )
    )
    tool_calls.append(
        LLMToolCall(
            tool_name=ToolName.GRAPH_TRAVERSE,
            query=symbol or target_path,
            direction="forward",
            rationale="Identify dependencies to stub or mock in unit tests",
        )
    )

    desc = f"Generate unit tests for {symbol} in {target_path}" if symbol else f"Generate unit tests for {target_path}"
    if request.focus_notes:
        desc += f" (focus: {request.focus_notes.strip()})"

    return InvestigationPlan(
        resolved_query=desc,
        investigation_type=InvestigationType.TEST_GENERATION,
        extracted_entities=[e for e in (target_path, symbol) if e],
        needs_clarification=False,
        required_evidence=[
            "Target implementation and exact signature",
            "Dependencies called by target",
            "Repository test conventions",
        ],
        tool_calls=tool_calls[:5],
    )
