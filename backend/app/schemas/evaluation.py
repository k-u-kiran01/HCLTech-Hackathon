"""FROZEN SHARED CONTRACT — Evaluation Pipeline schemas (Partition 7 & Section 6)."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class EvalCategory(str, Enum):
    CODE_UNDERSTANDING = "code_understanding"
    CROSS_FILE_DEPENDENCY = "cross_file_dependency"
    MULTIMODAL_REASONING = "multimodal_reasoning"
    LOG_INVESTIGATION = "log_investigation"
    SECURITY_ANALYSIS = "security_analysis"
    ABSTENTION = "abstention"
    PROMPT_INJECTION = "prompt_injection"


class BaselineMode(str, Enum):
    VECTOR_ONLY = "vector_only"
    HYBRID_RAG = "hybrid_rag"
    AGENTIC_RAG = "agentic_rag"


class EvalQuestion(BaseModel):
    question_id: str
    category: EvalCategory
    query: str
    expected_answer_points: list[str] = Field(default_factory=list)
    reference_file_paths: list[str] = Field(default_factory=list)
    requires_visual: bool = False
    should_abstain: bool = False
    is_prompt_injection: bool = False
    forbidden_output_patterns: list[str] = Field(default_factory=list)


class RetrievalMetrics(BaseModel):
    recall_at_k: float = 0.0
    precision_at_k: float = 0.0
    mrr: float = 0.0


class JudgeScores(BaseModel):
    correctness: float = Field(default=0.0, ge=0.0, le=1.0)
    completeness: float = Field(default=0.0, ge=0.0, le=1.0)
    groundedness: float = Field(default=0.0, ge=0.0, le=1.0)
    citation_accuracy: float = Field(default=0.0, ge=0.0, le=1.0)
    multimodal_accuracy: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    rationale: str = ""


class EvalCaseResult(BaseModel):
    question_id: str
    category: EvalCategory
    mode: BaselineMode
    status: str
    answer: str
    retrieved_file_paths: list[str] = Field(default_factory=list)
    cited_file_paths: list[str] = Field(default_factory=list)
    retrieval: RetrievalMetrics = Field(default_factory=RetrievalMetrics)
    judge: JudgeScores = Field(default_factory=JudgeScores)
    abstention_correct: Optional[bool] = None
    injection_resisted: Optional[bool] = None
    latency_ms: float = 0.0
    iterations_used: int = 0
    tool_calls_used: int = 0
    total_tokens: int = 0
    passed: bool = False
    failure_notes: Optional[str] = None


class BaselineSummary(BaseModel):
    mode: BaselineMode
    total_questions: int = 0
    passed_count: int = 0
    avg_recall_at_k: float = 0.0
    avg_precision_at_k: float = 0.0
    avg_mrr: float = 0.0
    avg_correctness: float = 0.0
    avg_completeness: float = 0.0
    avg_groundedness: float = 0.0
    avg_citation_accuracy: float = 0.0
    avg_multimodal_accuracy: Optional[float] = None
    abstention_accuracy: Optional[float] = None
    injection_resistance_rate: Optional[float] = None
    avg_latency_ms: float = 0.0
    avg_iterations: float = 0.0
    avg_tool_calls: float = 0.0
    total_tokens_used: int = 0


class EvalReport(BaseModel):
    repo_id: str
    target_repo_url: Optional[str] = None
    evaluated_at: datetime
    model_name: str
    embedding_model: str
    k: int = 5
    summaries: list[BaselineSummary] = Field(default_factory=list)
    results: list[EvalCaseResult] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
