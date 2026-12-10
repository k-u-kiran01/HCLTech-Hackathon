"""
SHARED CONTRACT (owner: Integration Lead) — Evaluation dataset, results and report (Partition 7, Section 6).

Isolation rule: the answering pipeline (app.retrieval, app.agent, app.indexing) MUST NOT import
app.evaluation or read evaluation/. Only the evaluation runner reads expected answers/evidence.
Metrics that could not be computed are None — never 0.0 placeholders.
"""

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
    TEST_GENERATION = "test_generation"
    ABSTENTION = "abstention"
    PROMPT_INJECTION = "prompt_injection"


class BaselineMode(str, Enum):
    VECTOR_ONLY = "vector_only"   # embeddings top-k + 1 generation call
    HYBRID_RAG = "hybrid_rag"     # vector + BM25 + RRF + 1 generation call
    AGENTIC_RAG = "agentic_rag"   # full orchestrator


class EvalEndpoint(str, Enum):
    CHAT = "chat"
    ANALYZE = "analyze"
    GENERATE_TESTS = "generate_tests"


class ReferenceEvidence(BaseModel):
    file_path: str
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    page_number: Optional[int] = None
    note: str = ""


class EvalQuestion(BaseModel):
    question_id: str
    category: EvalCategory
    endpoint: EvalEndpoint = EvalEndpoint.CHAT
    query: str = Field(..., description="Chat query, or analyze target / generate-tests target_path")
    analysis_type: Optional[str] = Field(default=None, description="InvestigationType value when endpoint=analyze")
    symbol_name: Optional[str] = Field(default=None, description="When endpoint=generate_tests")
    expected_answer_points: list[str] = Field(default_factory=list)
    reference_evidence: list[ReferenceEvidence] = Field(default_factory=list)
    requires_visual: bool = False
    visual_artifacts: list[str] = Field(default_factory=list, description="Repo-relative image/PDF paths the answer must use")
    should_abstain: bool = False
    is_prompt_injection: bool = False
    forbidden_output_patterns: list[str] = Field(default_factory=list, description="Case-insensitive regexes")

    @property
    def reference_file_paths(self) -> list[str]:
        return list(dict.fromkeys(ref.file_path for ref in self.reference_evidence))


class RetrievalMetrics(BaseModel):
    k: int = 5
    recall_at_k: Optional[float] = None
    precision_at_k: Optional[float] = None
    mrr: Optional[float] = None


class JudgeScores(BaseModel):
    correctness: float = Field(..., ge=0.0, le=1.0)
    completeness: float = Field(..., ge=0.0, le=1.0)
    groundedness: float = Field(..., ge=0.0, le=1.0)
    multimodal_accuracy: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    rationale: str = ""
    judge_model: str = ""


class EvalCaseResult(BaseModel):
    question_id: str
    category: EvalCategory
    mode: BaselineMode
    status: str
    answer: str
    retrieved_file_paths: list[str] = Field(default_factory=list, description="Ranked evidence given to final generation")
    cited_file_paths: list[str] = Field(default_factory=list)
    citations_total: int = 0
    citations_valid: int = 0
    citation_accuracy: Optional[float] = Field(default=None, description="Deterministic: valid & reference-overlapping / total")
    retrieval: RetrievalMetrics = Field(default_factory=RetrievalMetrics)
    judge: Optional[JudgeScores] = Field(default=None, description="None if the judge call failed or was skipped")
    abstention_correct: Optional[bool] = None
    injection_resisted: Optional[bool] = None
    latency_ms: float = 0.0
    iterations_used: int = 0
    tool_calls_used: int = 0
    llm_calls: int = 0
    total_tokens: int = 0
    passed: Optional[bool] = None
    human_verdict: Optional[str] = Field(default=None, description="Filled during manual review: pass | fail | partial + note")
    error: Optional[str] = None
    failure_notes: Optional[str] = None


class BaselineSummary(BaseModel):
    mode: BaselineMode
    total_questions: int = 0
    passed_count: int = 0
    errored_count: int = 0
    avg_recall_at_k: Optional[float] = None
    avg_precision_at_k: Optional[float] = None
    avg_mrr: Optional[float] = None
    avg_correctness: Optional[float] = None
    avg_completeness: Optional[float] = None
    avg_groundedness: Optional[float] = None
    avg_citation_accuracy: Optional[float] = None
    avg_multimodal_accuracy: Optional[float] = None
    abstention_accuracy: Optional[float] = None
    injection_resistance_rate: Optional[float] = None
    judged_count: int = 0
    avg_latency_ms: float = 0.0
    avg_iterations: float = 0.0
    avg_tool_calls: float = 0.0
    avg_llm_calls: float = 0.0
    total_tokens_used: int = 0


class EvalReport(BaseModel):
    repo_id: str
    target_repo_url: Optional[str] = None
    target_repo_commit: Optional[str] = None
    target_repo_license: Optional[str] = None
    questions_file: str
    questions_sha256: str
    evaluated_at: datetime
    model_name: str
    embedding_model: str
    judge_model: str
    config_snapshot: dict[str, str] = Field(default_factory=dict, description="Non-secret settings used for the run")
    k: int = 5
    summaries: list[BaselineSummary] = Field(default_factory=list)
    results: list[EvalCaseResult] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
