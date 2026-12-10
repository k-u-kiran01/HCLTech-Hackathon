"""
SHARED CONTRACT (owner: Integration Lead) — Gemini structured-output schemas.

EVERY model passed as `response_schema` to Gemini MUST live here (or be VisualInterpretation)
and pass `GeminiClient.check_schema_compatible` (run: python scripts/smoke_check.py).
Rules (verified offline against google-genai 3.8 in Gemini Developer API mode):
  * NO dict / Any / free-form object fields (they become `additionalProperties`, which the
    Developer API rejects; ToolCallRequest.arguments is therefore API-only).
  * Flat models, primitive lists, Literal/Enum for choices, Optional[...] = None for optional values.
Agent code converts these drafts into API schemas (app.schemas.rag) after deterministic validation.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.evidence import Modality, VisualInterpretation, VisualRelationship
from app.schemas.rag import FindingSeverity, InvestigationType, ToolCallRequest, ToolName


class LLMToolCall(BaseModel):
    """Flat tool call emitted by the LLM. Argument meaning per tool is documented in docs/SHARED_CONTRACTS.md §4.3."""

    tool_name: ToolName
    query: Optional[str] = Field(default=None, description="Search text, symbol name, graph target, entity, or visual question")
    file_path: Optional[str] = Field(default=None, description="Repo-relative path for inspect_file / visual_inspect / scans")
    modality: Optional[Modality] = None
    direction: Optional[Literal["forward", "reverse", "both"]] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    rationale: str = ""

    def to_request(self) -> ToolCallRequest:
        args = {
            k: (v.value if hasattr(v, "value") else v)
            for k, v in self.model_dump(exclude={"tool_name", "rationale"}).items()
            if v is not None
        }
        return ToolCallRequest(tool_name=self.tool_name, arguments=args, rationale=self.rationale)


class InvestigationPlan(BaseModel):
    """LLM call 1 (chat only; /analyze and /generate-tests use deterministic plan templates)."""

    resolved_query: str = Field(..., description="Standalone query with conversation references resolved")
    investigation_type: InvestigationType
    extracted_entities: list[str] = Field(default_factory=list, description="Files, symbols, routes, errors, diagrams named or implied")
    needs_clarification: bool = False
    clarification_question: Optional[str] = None
    required_evidence: list[str] = Field(default_factory=list, description="Evidence needed to answer, e.g. 'route handler for /login'")
    tool_calls: list[LLMToolCall] = Field(default_factory=list, description="At most 5 initial tool calls")


class ClaimDraft(BaseModel):
    claim: str = Field(..., description="One atomic technical statement made in the answer")
    citation_ids: list[str] = Field(default_factory=list, description="Evidence tags such as E1, E3")
    basis: Literal["observed", "inferred"] = "observed"


class FindingDraft(BaseModel):
    title: str
    category: str
    severity: FindingSeverity = FindingSeverity.INFO
    description: str
    file_path: Optional[str] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    recommendation: Optional[str] = None
    citation_ids: list[str] = Field(default_factory=list)


class AgentStepDecision(BaseModel):
    """
    LLM call 2 (once per iteration): reason over fenced evidence AND either answer, continue, or abstain.
    Merges the former 'reasoner' and 'generator' calls to save one call per iteration.
    On the last iteration the prompt forbids decision='continue'.
    """

    decision: Literal["answer", "continue", "abstain"]
    reasoning_summary: str = Field(default="", description="2-4 sentences; shown in the trace, not as the answer")
    cross_modal_connections: list[str] = Field(default_factory=list, description="e.g. 'Diagram box Auth Service [E4] -> app/services/auth.py [E2]'")
    contradictions: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    next_tool_calls: list[LLMToolCall] = Field(default_factory=list, description="Only when decision='continue' (max 4)")
    answer_markdown: str = Field(default="", description="Final answer with inline [E#] tags; empty unless decision != 'continue'")
    claims: list[ClaimDraft] = Field(default_factory=list)
    findings: list[FindingDraft] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ClaimCheck(BaseModel):
    claim_index: int = Field(..., description="Index into the submitted claims list")
    supported: bool
    reason: str = ""


class VerificationResult(BaseModel):
    """LLM call 3 (optional, ENABLE_LLM_VERIFIER): checks claims ONLY against the evidence they cite."""

    checks: list[ClaimCheck] = Field(default_factory=list)
    revised_answer_markdown: str = Field(default="", description="Answer with unsupported statements removed; keep [E#] tags")


class VisualInspectionResult(BaseModel):
    """Output of the visual_inspect tool (vision model on the ORIGINAL image + fenced code context)."""

    observations: list[str] = Field(default_factory=list, description="What is visibly present, verbatim labels where possible")
    entities: list[str] = Field(default_factory=list)
    relationships: list[VisualRelationship] = Field(default_factory=list)
    matches_with_context: list[str] = Field(default_factory=list, description="Visual element -> code element correspondences")
    mismatches_with_context: list[str] = Field(default_factory=list, description="Shown in image but absent in code, or vice versa")
    answer: str = ""


class CrossModalCandidateChoice(BaseModel):
    entity: str
    candidate_index: Optional[int] = Field(default=None, description="Index into the candidate list, or null if none match")
    relation_type: str = "depicts_component"
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    rationale: str = ""


class CrossModalResolution(BaseModel):
    """Optional ingestion-time LLM call (Agent 2): ONE batched call per repository, results always INFERRED."""

    choices: list[CrossModalCandidateChoice] = Field(default_factory=list)


class TestCaseDraft(BaseModel):
    name: str
    description: str
    test_type: Literal["unit", "edge_case", "error_handling", "security"] = "unit"
    code: str


class TestSuiteDraft(BaseModel):
    """Final generation for /api/generate-tests. Never executed."""

    testing_framework: str
    suggested_test_file_path: str
    target_behavior_explanation: str = Field(..., description="With inline [E#] tags")
    test_cases: list[TestCaseDraft] = Field(default_factory=list)
    full_test_code: str
    citation_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class RerankItem(BaseModel):
    index: int
    score: int = Field(..., ge=0, le=10)


class RerankScores(BaseModel):
    items: list[RerankItem] = Field(default_factory=list)


class JudgeVerdict(BaseModel):
    """Evaluation judge output (evaluation runner only)."""

    correctness: float = Field(..., ge=0.0, le=1.0)
    completeness: float = Field(..., ge=0.0, le=1.0)
    groundedness: float = Field(..., ge=0.0, le=1.0)
    multimodal_accuracy: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    rationale: str = ""


# Every structured-output schema used anywhere in the app. smoke_check.py validates all of them offline.
GEMINI_RESPONSE_SCHEMAS: tuple[type[BaseModel], ...] = (
    VisualInterpretation,
    InvestigationPlan,
    AgentStepDecision,
    VerificationResult,
    VisualInspectionResult,
    CrossModalResolution,
    TestSuiteDraft,
    RerankScores,
    JudgeVerdict,
)
