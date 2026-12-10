"""FROZEN SHARED CONTRACT — Agentic RAG Chat, Analysis, Citations, Traces & Test Generation."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.schemas.evidence import Modality


class InvestigationType(str, Enum):
    CODE_UNDERSTANDING = "code_understanding"
    IMPACT_ANALYSIS = "impact_analysis"
    ROOT_CAUSE_ANALYSIS = "root_cause_analysis"
    SECURITY_ANALYSIS = "security_analysis"
    TEST_GENERATION = "test_generation"
    MULTIMODAL_ANALYSIS = "multimodal_analysis"


class ToolName(str, Enum):
    VECTOR_SEARCH = "vector_search"
    BM25_SEARCH = "bm25_search"
    SYMBOL_LOOKUP = "symbol_lookup"
    GRAPH_TRAVERSE = "graph_traverse"
    INSPECT_FILE = "inspect_file"
    VISUAL_INSPECT = "visual_inspect"
    STATIC_SECURITY_SCAN = "static_security_scan"


class ToolCallRequest(BaseModel):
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
    snippet: str = Field(default="", description="Short verbatim excerpt supporting the claim")
    verified: bool = True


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
    status: str = Field(
        ...,
        description="COMPLETE | PARTIAL | ABSTAINED | NEEDS_CLARIFICATION",
    )
    answer: str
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
        description="architecture/multimodal, impact_analysis, root_cause_analysis, security_analysis, or code_understanding",
    )
    target: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Target file path, symbol name, error message/log excerpt, diagram path, or question",
    )
    additional_context: Optional[str] = Field(default=None, max_length=4000)


class AnalyzeResponse(BaseModel):
    repo_id: str
    analysis_type: InvestigationType
    status: str = Field(..., description="COMPLETE | PARTIAL | ABSTAINED")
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
    status: str = Field(..., description="COMPLETE | PARTIAL | ABSTAINED")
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
    tool_trace: list[ToolCallTrace] = Field(default_factory=list)
    status: Optional[str] = None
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
