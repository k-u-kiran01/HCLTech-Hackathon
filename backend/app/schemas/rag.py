"""SHARED CONTRACT (owner: Integration Lead) — Agentic RAG Chat, Analysis, Citations, Traces & Test Generation.

These are API schemas. LLM response schemas live in app.schemas.llm (no dict/Any fields there).
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.evidence import Modality


class InvestigationType(str, Enum):
    CODE_UNDERSTANDING = "code_understanding"
    IMPACT_ANALYSIS = "impact_analysis"
    ROOT_CAUSE_ANALYSIS = "root_cause_analysis"
    SECURITY_ANALYSIS = "security_analysis"
    TEST_GENERATION = "test_generation"
    MULTIMODAL_ANALYSIS = "multimodal_analysis"


class ResponseStatus(str, Enum):
    COMPLETE = "COMPLETE"                      # every retained claim verified against cited evidence
    PARTIAL = "PARTIAL"                        # some claims removed or evidence incomplete; limitations listed
    ABSTAINED = "ABSTAINED"                    # repository evidence insufficient; no unsupported answer given
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"  # chat only; clarification_question is set


class ErrorCode(str, Enum):
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
    AUTH_CONFLICT = "AUTH_CONFLICT"
    FORBIDDEN_REPO_ACCESS = "FORBIDDEN_REPO_ACCESS"
    INVALID_GITHUB_URL = "INVALID_GITHUB_URL"
    INVALID_ZIP_ARCHIVE = "INVALID_ZIP_ARCHIVE"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    INVALID_PATH = "INVALID_PATH"
    REPO_NOT_READY = "REPO_NOT_READY"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ErrorResponse(BaseModel):
    """Body of EVERY non-2xx response (including 422: field errors go in `errors`, `detail` stays a string)."""

    detail: str
    error_code: ErrorCode
    errors: Optional[list[dict[str, Any]]] = None


class ToolName(str, Enum):
    VECTOR_SEARCH = "vector_search"
    BM25_SEARCH = "bm25_search"
    SYMBOL_LOOKUP = "symbol_lookup"
    GRAPH_TRAVERSE = "graph_traverse"
    INSPECT_FILE = "inspect_file"
    VISUAL_INSPECT = "visual_inspect"
    CROSS_MODAL_LINKS = "cross_modal_links"
    STATIC_SECURITY_SCAN = "static_security_scan"


class ToolCallRequest(BaseModel):
    """Internal/trace representation. The LLM emits app.schemas.llm.LLMToolCall instead (flat, schema-safe)."""

    tool_name: ToolName
    arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""


class ToolCallTrace(BaseModel):
    step: int
    iteration: int
    tool_name: ToolName
    arguments: dict[str, Any] = Field(default_factory=dict)
    success: bool = True
    results_count: int = 0
    duration_ms: float = 0.0
    error: Optional[str] = None


class Citation(BaseModel):
    """Verified evidence citation attached to every answer / analysis finding."""

    citation_id: str = Field(..., description="Display tag such as E1, E2")
    evidence_id: str
    modality: Modality
    file_path: str
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    page_number: Optional[int] = None
    artifact_ref: Optional[str] = None
    artifact_root: Literal["source", "artifacts"] = "source"
    symbol_names: list[str] = Field(default_factory=list)
    snippet: str = Field(default="", description="Short verbatim excerpt (<= 600 chars) from the evidence content")
    verified: bool = Field(default=True, description="False only if kept for transparency but not claim-verified")


class FindingSeverity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class AnalysisFinding(BaseModel):
    title: str
    category: str
    severity: FindingSeverity = FindingSeverity.INFO
    description: str
    file_path: Optional[str] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    recommendation: Optional[str] = None
    citation_ids: list[str] = Field(default_factory=list)


class ConversationTurn(BaseModel):
    role: str = Field(..., pattern=r"^(user|assistant)$")
    content: str
    timestamp: Optional[datetime] = None


class BudgetUsage(BaseModel):
    iterations_used: int = 0
    tool_calls_used: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_ms: float = 0.0


# ------------------------------------------------------------------------------
# POST /api/chat
# ------------------------------------------------------------------------------
class ChatRequest(BaseModel):
    repo_id: str
    query: str = Field(..., min_length=1, max_length=4000)
    conversation_id: Optional[str] = None
    clarification_response: Optional[str] = Field(
        default=None,
        description="Optional clarification provided in response to a prior ambiguity check",
    )


class ChatResponse(BaseModel):
    conversation_id: str
    repo_id: str
    investigation_type: InvestigationType
    status: ResponseStatus
    answer: str = Field(..., description="Markdown with inline [E1] citation tags that map to `citations`")
    clarification_question: Optional[str] = None
    citations: list[Citation] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    unsupported_claims_removed: list[str] = Field(default_factory=list)
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    budget_usage: BudgetUsage = Field(default_factory=BudgetUsage)
    created_at: datetime


# ------------------------------------------------------------------------------
# POST /api/analyze
# ------------------------------------------------------------------------------
class AnalyzeRequest(BaseModel):
    repo_id: str
    analysis_type: InvestigationType = Field(
        ...,
        description="multimodal_analysis (architecture/diagram-to-code consistency), impact_analysis, root_cause_analysis, security_analysis, or code_understanding (feature/API flow). test_generation is rejected: use /api/generate-tests",
    )
    target: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Target file path, symbol name, error message/log excerpt, diagram path, or question",
    )
    additional_context: Optional[str] = Field(default=None, max_length=4000)

    @field_validator("analysis_type")
    @classmethod
    def _reject_test_generation(cls, value: InvestigationType) -> InvestigationType:
        if value == InvestigationType.TEST_GENERATION:
            raise ValueError("use POST /api/generate-tests for test generation")
        return value


class AnalyzeResponse(BaseModel):
    repo_id: str
    analysis_type: InvestigationType
    status: ResponseStatus
    summary: str
    findings: list[AnalysisFinding] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    budget_usage: BudgetUsage = Field(default_factory=BudgetUsage)
    created_at: datetime


# ------------------------------------------------------------------------------
# POST /api/generate-tests
# ------------------------------------------------------------------------------
class GenerateTestsRequest(BaseModel):
    repo_id: str
    target_path: str = Field(..., min_length=1, max_length=500, description="File path or module")
    symbol_name: Optional[str] = Field(default=None, max_length=256, description="Specific function or class")
    testing_framework: Optional[str] = Field(
        default=None,
        description="Optional hint e.g. pytest, jest, unittest; auto-detected if omitted",
    )
    focus_notes: Optional[str] = Field(default=None, max_length=2000)


class GeneratedTestCase(BaseModel):
    name: str
    description: str
    test_type: str = Field(default="unit", description="unit | edge_case | error_handling | security")
    code: str


class GenerateTestsResponse(BaseModel):
    repo_id: str
    target_path: str
    symbol_name: Optional[str] = None
    testing_framework: str
    status: ResponseStatus
    target_behavior_explanation: str
    suggested_test_file_path: str
    full_test_code: str
    test_cases: list[GeneratedTestCase] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    budget_usage: BudgetUsage = Field(default_factory=BudgetUsage)
    manual_review_required: bool = True
    auto_executed: bool = False
    safety_notice: str = (
        "Suggested unit tests are generated for manual review only and have NOT been executed automatically."
    )
    created_at: datetime


# ------------------------------------------------------------------------------
# GET /api/conversations/{repo_id}
# ------------------------------------------------------------------------------
class StoredMessage(BaseModel):
    message_id: str
    role: str
    content: str
    citations: list[Citation] = Field(default_factory=list)
    findings: list[AnalysisFinding] = Field(default_factory=list)
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    status: Optional[ResponseStatus] = None
    created_at: datetime


class ConversationSummary(BaseModel):
    conversation_id: str
    repo_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[StoredMessage] = Field(default_factory=list)


class ConversationHistoryResponse(BaseModel):
    repo_id: str
    conversations: list[ConversationSummary] = Field(default_factory=list)
