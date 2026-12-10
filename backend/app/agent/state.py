"""
InvestigationState tracking iteration, tool/visual budgets, wall-clock timeout, token usage,
collected evidence, execution traces, and limitations (Agent 3, Phase 3a).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional, Sequence

from app.config import settings
from app.core.gemini_client import LLMUsage
from app.schemas.evidence import EvidenceObject
from app.schemas.rag import BudgetUsage, InvestigationType, ToolCallTrace


@dataclass
class InvestigationState:
    """Mutable per-request state for a bounded agentic investigation."""

    repo_id: str
    query: str
    investigation_type: InvestigationType = InvestigationType.CODE_UNDERSTANDING
    iteration: int = 0
    tool_calls_used: int = 0
    visual_calls_used: int = 0
    start_time: float = field(default_factory=time.monotonic)
    usage: LLMUsage = field(default_factory=LLMUsage)
    evidence: dict[str, EvidenceObject] = field(default_factory=dict)
    evidence_lists: list[list[EvidenceObject]] = field(default_factory=list)
    executed_signatures: set[str] = field(default_factory=set)
    tool_trace: list[ToolCallTrace] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    last_new_evidence_count: int = 0
    budget_hit: bool = False
    timeout_hit: bool = False
    reasoning_notes: list[str] = field(default_factory=list)
    required_evidence: list[str] = field(default_factory=list)

    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self.start_time)

    def elapsed_ms(self) -> float:
        return round(self.elapsed_seconds() * 1000.0, 2)

    def add_limitation(self, message: str) -> None:
        if message and message not in self.limitations:
            self.limitations.append(message)

    def add_evidence_batch(self, items: Sequence[EvidenceObject]) -> int:
        """
        Add a ranked batch of evidence objects to the state pool.
        Returns the count of newly discovered unique `evidence_id`s.
        """
        batch = list(items)
        if not batch:
            return 0
        self.evidence_lists.append(batch)
        new_count = 0
        for ev in batch:
            if ev.evidence_id not in self.evidence:
                self.evidence[ev.evidence_id] = ev
                new_count += 1
            elif "link_status" in ev.metadata and "link_status" not in self.evidence[ev.evidence_id].metadata:
                self.evidence[ev.evidence_id] = ev
        return new_count

    def can_continue(self) -> tuple[bool, Optional[str]]:
        """
        Check bounded loop invariants:
          1. max iterations (`settings.agent_max_iterations`)
          2. max tool calls (`settings.agent_max_tool_calls`)
          3. wall-clock timeout (`settings.agent_timeout_seconds`)
          4. progress (new evidence retrieved in the most recent iteration once iteration >= 1)
        """
        if self.iteration >= settings.agent_max_iterations:
            self.budget_hit = True
            return False, f"Reached maximum iteration budget ({settings.agent_max_iterations})."

        if self.tool_calls_used >= settings.agent_max_tool_calls:
            self.budget_hit = True
            return False, f"Reached maximum tool call budget ({settings.agent_max_tool_calls})."

        if self.elapsed_seconds() >= settings.agent_timeout_seconds:
            self.timeout_hit = True
            return False, f"Reached investigation timeout ({settings.agent_timeout_seconds}s)."

        if self.iteration >= 1 and self.last_new_evidence_count <= 0:
            return False, "No new evidence was retrieved in the last iteration."

        return True, None

    def is_last_allowed_iteration(self) -> bool:
        """True when the current step decision must NOT request `continue`."""
        if self.iteration >= settings.agent_max_iterations:
            return True
        if self.tool_calls_used >= settings.agent_max_tool_calls:
            return True
        if self.elapsed_seconds() >= settings.agent_timeout_seconds * 0.85:
            return True
        return False

    def to_budget_usage(self) -> BudgetUsage:
        return BudgetUsage(
            iterations_used=self.iteration,
            tool_calls_used=self.tool_calls_used,
            input_tokens=self.usage.input_tokens,
            output_tokens=self.usage.output_tokens,
            thinking_tokens=self.usage.thinking_tokens,
            latency_ms=self.elapsed_ms(),
        )
