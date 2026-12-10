"""
Three-stage grounded verification & output guard (Agent 3, Phase 3b):
  1. Deterministic citation validation: every `[E#]` exists in `citation_map`, belongs to
     `repo.repo_id`, resolves safely via `safe_resolve`, exists on disk, and has a valid line range.
     Strips invalid tags and drops claims with no valid citation.
  2. Optional LLM verifier (`settings.enable_llm_verifier`): ONE `VerificationResult` call that
     sees ONLY the cited evidence; removes unsupported claims and adopts `revised_answer_markdown`.
  3. Output guard: redacts strings matching secrets, API keys, private key blocks, or env vars.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.agent.prompts import SYSTEM_INSTRUCTION, build_verifier_prompt
from app.agent.state import InvestigationState
from app.config import PLACEHOLDER_PREFIX, settings
from app.core.gemini_client import (
    GeminiCallError,
    GeminiUnavailableError,
    StructuredOutputError,
    gemini_client,
)
from app.core.storage import UnsafePathError, safe_resolve
from app.retrieval.fusion import neutralize_untrusted_text
from app.schemas.evidence import EvidenceObject
from app.schemas.llm import ClaimDraft, FindingDraft, VerificationResult
from app.schemas.rag import AnalysisFinding, Citation, ResponseStatus
from app.schemas.repository import RepoContext

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"\[(E\d+)\]")
_MULTI_TAG_RE = re.compile(r"\[(E\d+(?:\s*[,;]\s*E\d+)+)\]")
_MAX_SNIPPET_CHARS = 600

_REDACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END [^-]+-----"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bAQ\.[0-9A-Za-z._-]{30,}\b"),
    re.compile(r"\bsk-(?:live|test|proj)?[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{30,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\b(GEMINI_API_KEY|JWT_SECRET_KEY|JWT_SECRET)\s*[:=]\s*['\"]?[^\s'\",;]{4,}['\"]?"),
)


@dataclass
class VerifiedOutput:
    status: ResponseStatus
    answer_markdown: str
    citations: list[Citation] = field(default_factory=list)
    findings: list[AnalysisFinding] = field(default_factory=list)
    unsupported_claims_removed: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


def redact_secrets(text: str) -> str:
    """Output guard: redact secret values, API keys, private-key blocks, and env-var leaks."""
    if not text:
        return ""
    out = text

    # Redact live configured secret values if they ever appear verbatim
    for secret_val in (settings.gemini_api_key.strip(), settings.jwt_secret_key.strip()):
        if secret_val and len(secret_val) >= 8 and not secret_val.startswith(PLACEHOLDER_PREFIX):
            if secret_val in out:
                out = out.replace(secret_val, "[REDACTED]")

    for pattern in _REDACT_PATTERNS:
        out = pattern.sub("[REDACTED]", out)

    return out


def normalize_citation_tags(text: str) -> str:
    """Expand multi-tag brackets such as `[E1, E2]` or `[E1; E3]` into `[E1][E2]`."""
    if not text:
        return ""

    def _expand(match: re.Match[str]) -> str:
        parts = re.split(r"\s*[,;]\s*", match.group(1).strip())
        return "".join(f"[{p}]" for p in parts if p)

    return _MULTI_TAG_RE.sub(_expand, text)


def extract_citation_tags(text: str) -> list[str]:
    """Return unique `[E#]` citation IDs in order of first appearance."""
    normalized = normalize_citation_tags(text or "")
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _TAG_RE.finditer(normalized):
        cid = match.group(1)
        if cid not in seen:
            seen.add(cid)
            ordered.append(cid)
    return ordered


def _validate_evidence_object(ev: EvidenceObject, repo_id: str, line_count_cache: dict[str, int]) -> bool:
    if ev.repo_id != repo_id:
        return False

    # Check artifact_ref if set (images, rendered PDF pages, visual inspection findings)
    if ev.artifact_ref:
        resolved = None
        for root in (ev.artifact_root, ("artifacts" if ev.artifact_root == "source" else "source")):
            try:
                cand = safe_resolve(repo_id, ev.artifact_ref, root)
                if cand.is_file():
                    resolved = cand
                    break
            except UnsafePathError:
                continue
        if resolved is None:
            return False
        return True

    # Standard source file validation via safe_resolve
    try:
        resolved_src = safe_resolve(repo_id, ev.file_path, "source")
    except UnsafePathError:
        return False

    if not resolved_src.is_file():
        return False

    # Validate line range if present
    if ev.start_line is not None or ev.end_line is not None:
        key = str(resolved_src)
        total = line_count_cache.get(key)
        if total is None:
            try:
                raw_text = resolved_src.read_text(encoding="utf-8", errors="replace")
                total = len(raw_text.splitlines())
                if raw_text.endswith("\n"):
                    # Allow trailing-newline off-by-one from split("\n") line counters
                    total = max(total, len(raw_text.split("\n")))
            except OSError:
                return False
            line_count_cache[key] = total
        if total <= 0:
            return False
        start = ev.start_line if ev.start_line is not None else 1
        end = ev.end_line if ev.end_line is not None else start
        if start < 1 or end < start or start > total or end > total:
            return False

    return True


def validate_citation_map(
    citation_map: dict[str, EvidenceObject],
    repo_id: str,
) -> dict[str, EvidenceObject]:
    """Return subset of `citation_map` whose evidence belongs to `repo_id` and resolves validly on disk."""
    valid: dict[str, EvidenceObject] = {}
    line_cache: dict[str, int] = {}
    for cid, ev in citation_map.items():
        if _validate_evidence_object(ev, repo_id, line_cache):
            valid[cid] = ev
        else:
            logger.debug("Dropped invalid citation %s (%s:%s-%s)", cid, ev.file_path, ev.start_line, ev.end_line)
    return valid


def strip_invalid_tags(text: str, valid_cids: set[str]) -> tuple[str, list[str]]:
    """Normalize multi-tag brackets and strip any `[E#]` tags not in `valid_cids`. Returns `(cleaned_text, removed_tags)`."""
    removed: list[str] = []
    normalized = normalize_citation_tags(text or "")

    def _repl(match: re.Match[str]) -> str:
        cid = match.group(1)
        if cid in valid_cids:
            return match.group(0)
        if cid not in removed:
            removed.append(cid)
        return ""

    cleaned = _TAG_RE.sub(_repl, normalized)
    # Clean up any double spaces left behind by stripped tags without disturbing markdown newlines
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip(), removed


def _fence_cited_subset(
    used_cids: Sequence[str],
    valid_map: dict[str, EvidenceObject],
) -> str:
    """Fence ONLY the cited evidence items while preserving their original `E#` tags."""
    blocks: list[str] = []
    for cid in used_cids:
        ev = valid_map.get(cid)
        if ev is None:
            continue
        attrs = [
            f'citation_id="{cid}"',
            f'evidence_id="{ev.evidence_id}"',
            f'modality="{ev.modality.value}"',
            f'file_path="{ev.file_path}"',
        ]
        if ev.start_line is not None and ev.end_line is not None:
            attrs.append(f'lines="{ev.start_line}-{ev.end_line}"')
        if ev.page_number is not None:
            attrs.append(f'page="{ev.page_number}"')
        if ev.artifact_ref:
            attrs.append(f'artifact_ref="{ev.artifact_ref}"')
        body = neutralize_untrusted_text(ev.content)
        blocks.append(f"<untrusted_repo_evidence {' '.join(attrs)}>\n{body}\n</untrusted_repo_evidence>")
    return "\n\n".join(blocks)


def make_snippet(content: str, limit: int = _MAX_SNIPPET_CHARS) -> str:
    text = (content or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def build_citations(
    used_cids: Sequence[str],
    valid_map: dict[str, EvidenceObject],
) -> list[Citation]:
    """Build `Citation` objects ONLY for verified tags actually referenced in the output."""
    citations: list[Citation] = []
    seen: set[str] = set()
    for cid in used_cids:
        if cid in seen or cid not in valid_map:
            continue
        seen.add(cid)
        ev = valid_map[cid]
        citations.append(
            Citation(
                citation_id=cid,
                evidence_id=ev.evidence_id,
                modality=ev.modality,
                file_path=ev.file_path,
                start_line=ev.start_line,
                end_line=ev.end_line,
                page_number=ev.page_number,
                artifact_ref=ev.artifact_ref,
                artifact_root=ev.artifact_root,
                symbol_names=list(ev.symbol_names),
                snippet=redact_secrets(make_snippet(ev.content)),
                verified=True,
            )
        )
    return citations


def _normalize_cid(raw: str) -> str:
    return (raw or "").strip().lstrip("[").rstrip("]")


def verify_and_finalize(
    *,
    query: str,
    raw_answer: str,
    claims: Sequence[ClaimDraft],
    findings: Sequence[FindingDraft],
    citation_map: dict[str, EvidenceObject],
    repo: RepoContext,
    state: InvestigationState,
    abstained: bool = False,
    degraded: bool = False,
) -> VerifiedOutput:
    """
    Execute Stage 1 (deterministic), Stage 2 (optional LLM verifier), and Stage 3 (output redaction)
    to produce verified answer text, citations, findings, and final `ResponseStatus`.
    """
    valid_map = validate_citation_map(citation_map, repo.repo_id)
    valid_cids = set(valid_map.keys())

    # Stage 1: deterministic tag validation on answer, claims, and findings
    cleaned_answer, stripped_answer_tags = strip_invalid_tags(raw_answer, valid_cids)
    unsupported_removed: list[str] = []

    if stripped_answer_tags:
        state.add_limitation(
            f"Removed {len(stripped_answer_tags)} invalid or unresolvable citation tag(s): {', '.join(stripped_answer_tags)}."
        )

    valid_claims: list[ClaimDraft] = []
    for cl in claims:
        kept_cids = [_normalize_cid(c) for c in cl.citation_ids if _normalize_cid(c) in valid_cids]
        if kept_cids:
            valid_claims.append(cl.model_copy(update={"citation_ids": list(dict.fromkeys(kept_cids))}))
        else:
            unsupported_removed.append(f"Dropped uncited/invalid-citation claim: {cl.claim}")

    verified_findings: list[AnalysisFinding] = []
    for f in findings:
        f_desc, _ = strip_invalid_tags(f.description, valid_cids)
        kept_cids = [_normalize_cid(c) for c in f.citation_ids if _normalize_cid(c) in valid_cids]
        # Also pull any valid inline tags from description
        for tag in extract_citation_tags(f_desc):
            if tag not in kept_cids:
                kept_cids.append(tag)
        if f.citation_ids and not kept_cids:
            unsupported_removed.append(f"Dropped finding with no valid citation: {f.title}")
            continue
        verified_findings.append(
            AnalysisFinding(
                title=redact_secrets(f.title),
                category=f.category,
                severity=f.severity,
                description=redact_secrets(f_desc),
                file_path=f.file_path,
                start_line=f.start_line,
                end_line=f.end_line,
                recommendation=redact_secrets(f.recommendation) if f.recommendation else None,
                citation_ids=kept_cids,
            )
        )

    # Stage 2: optional LLM verifier (sees ONLY cited evidence)
    if (
        settings.enable_llm_verifier
        and not abstained
        and valid_claims
        and not state.timeout_hit
        and state.elapsed_seconds() < settings.agent_timeout_seconds
    ):
        cited_for_verifier: list[str] = []
        for tag in extract_citation_tags(cleaned_answer):
            if tag not in cited_for_verifier:
                cited_for_verifier.append(tag)
        for cl in valid_claims:
            for cid in cl.citation_ids:
                if cid not in cited_for_verifier:
                    cited_for_verifier.append(cid)

        cited_fenced = _fence_cited_subset(cited_for_verifier, valid_map)
        if cited_fenced:
            v_prompt = build_verifier_prompt(query, cleaned_answer, valid_claims, cited_fenced)
            try:
                v_res = gemini_client.generate_structured(
                    v_prompt,
                    VerificationResult,
                    system_instruction=SYSTEM_INSTRUCTION,
                    model=settings.gemini_reasoning_model,
                    thinking_level=settings.gemini_verifier_thinking_level,
                )
                state.usage.add(v_res.usage)

                supported_indices: set[int] = set()
                for chk in v_res.parsed.checks:
                    if 0 <= chk.claim_index < len(valid_claims):
                        if chk.supported:
                            supported_indices.add(chk.claim_index)
                        else:
                            reason = f" ({chk.reason})" if chk.reason else ""
                            unsupported_removed.append(
                                f"Unsupported claim removed: {valid_claims[chk.claim_index].claim}{reason}"
                            )
                # Keep claims not explicitly rejected (defensive if model omits an index)
                rejected_indices = {
                    chk.claim_index
                    for chk in v_res.parsed.checks
                    if 0 <= chk.claim_index < len(valid_claims) and not chk.supported
                }
                valid_claims = [c for idx, c in enumerate(valid_claims) if idx not in rejected_indices]

                if v_res.parsed.revised_answer_markdown.strip():
                    cleaned_answer, rev_stripped = strip_invalid_tags(
                        v_res.parsed.revised_answer_markdown, valid_cids
                    )
                    if rev_stripped:
                        stripped_answer_tags.extend(rev_stripped)
            except GeminiUnavailableError:
                raise
            except (GeminiCallError, StructuredOutputError) as exc:
                logger.warning("LLM verifier failed (%s); keeping deterministic verification.", exc)
                state.add_limitation(f"LLM verification step failed ({exc}); deterministic citation checks applied.")
                degraded = True

    # Stage 3: Output guard (secret & env redaction)
    final_answer = redact_secrets(cleaned_answer)
    unsupported_removed = [redact_secrets(item) for item in unsupported_removed]
    final_limitations = [redact_secrets(lim) for lim in state.limitations]

    # Collect ONLY tags actually used in the final answer and verified findings
    used_tags = extract_citation_tags(final_answer)
    for vf in verified_findings:
        for cid in vf.citation_ids:
            if cid not in used_tags and cid in valid_cids:
                used_tags.append(cid)

    citations = build_citations(used_tags, valid_map)

    # Determine final ResponseStatus
    if abstained:
        status = ResponseStatus.ABSTAINED
        if not final_answer:
            final_answer = (
                "Insufficient evidence was found in the repository to answer this question reliably."
            )
    elif not citations and not valid_claims:
        status = ResponseStatus.ABSTAINED
        if not final_answer:
            final_answer = (
                "No verifiable repository evidence supported a grounded answer to this question."
            )
        if "No supported claims remained after citation verification." not in final_limitations:
            final_limitations.append("No supported claims remained after citation verification.")
    elif unsupported_removed or state.budget_hit or state.timeout_hit or degraded or stripped_answer_tags:
        status = ResponseStatus.PARTIAL
    else:
        status = ResponseStatus.COMPLETE

    return VerifiedOutput(
        status=status,
        answer_markdown=final_answer,
        citations=citations,
        findings=verified_findings,
        unsupported_claims_removed=unsupported_removed,
        limitations=final_limitations,
    )
