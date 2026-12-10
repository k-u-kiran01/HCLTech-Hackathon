"""
CLI Evaluation Runner (Agent 3, Phase 4).

Usage (from `backend/`):
    python -m app.evaluation.run_eval \\
        --repo-id <ID> \\
        --questions ../evaluation/questions.json \\
        --modes agentic_rag,hybrid_rag,vector_only \\
        --k 5 \\
        --out ../evaluation/results/<YYYYMMDD-HHMM>

Writes:
  - `cases.jsonl`  (raw responses, citations, tool traces, and per-case metrics)
  - `report.json`  (`EvalReport` with commit, licence, questions sha256, models, non-secret config)
  - `report.md`    (summary per mode, per-category table, per-question table, failures, limitations, repro commands)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.config import settings
from app.core.storage import write_json_atomic
from app.evaluation.baselines import BaselineRunOutput, build_repo_context, run_mode
from app.evaluation.metrics import (
    compute_citation_accuracy,
    compute_retrieval_metrics,
    evaluate_abstention,
    evaluate_passed,
    evaluate_prompt_injection,
    run_llm_judge,
    summarize_mode,
)
from app.schemas.evaluation import (
    BaselineMode,
    BaselineSummary,
    EvalCaseResult,
    EvalQuestion,
    EvalReport,
)

logger = logging.getLogger(__name__)


def _non_secret_config_snapshot(k: int) -> dict[str, str]:
    """Snapshot ONLY non-secret runtime settings for evaluation reproducibility."""
    return {
        "gemini_reasoning_model": settings.gemini_reasoning_model,
        "gemini_reasoning_thinking_level": settings.gemini_reasoning_thinking_level or "default",
        "gemini_vision_model": settings.gemini_vision_model,
        "gemini_vision_thinking_level": settings.gemini_vision_thinking_level or "default",
        "gemini_verifier_thinking_level": settings.gemini_verifier_thinking_level or "default",
        "gemini_embedding_model": settings.gemini_embedding_model,
        "gemini_embedding_dim": str(settings.gemini_embedding_dim),
        "gemini_eval_judge_model": settings.gemini_eval_judge_model,
        "gemini_eval_judge_thinking_level": settings.gemini_eval_judge_thinking_level or "default",
        "enable_llm_verifier": str(settings.enable_llm_verifier),
        "enable_llm_reranker": str(settings.enable_llm_reranker),
        "agent_max_iterations": str(settings.agent_max_iterations),
        "agent_max_tool_calls": str(settings.agent_max_tool_calls),
        "agent_max_visual_calls": str(settings.agent_max_visual_calls),
        "agent_max_evidence_tokens": str(settings.agent_max_evidence_tokens),
        "agent_timeout_seconds": str(settings.agent_timeout_seconds),
        "retrieval_rrf_k": str(settings.retrieval_rrf_k),
        "eval_k": str(k),
    }


def _fmt_opt(val: Optional[float], digits: int = 3) -> str:
    return f"{val:.{digits}f}" if val is not None else "n/a"


def _fmt_pass(val: Optional[bool]) -> str:
    if val is True:
        return "PASS"
    if val is False:
        return "FAIL"
    return "n/a"


def _escape_md(text: str, max_len: int = 140) -> str:
    flat = " ".join((text or "").split())
    if len(flat) > max_len:
        flat = flat[: max_len - 3].rstrip() + "..."
    return flat.replace("|", "\\|")


def render_report_markdown(
    report: EvalReport,
    questions_by_id: dict[str, EvalQuestion],
    repro_command: str,
) -> str:
    lines: list[str] = [
        f"# CodeSense Evaluation Report — `{report.repo_id}`",
        "",
        "## 1. Run Metadata",
        f"- **Evaluated at (UTC):** `{report.evaluated_at.isoformat()}`",
        f"- **Repository ID:** `{report.repo_id}`",
        f"- **Target repo URL:** {report.target_repo_url or 'n/a'}",
        f"- **Target repo commit:** `{report.target_repo_commit or 'n/a'}`",
        f"- **Target repo licence:** {report.target_repo_license or 'n/a'}",
        f"- **Questions file:** `{report.questions_file}` (sha256: `{report.questions_sha256}`)",
        f"- **Models:** reasoning=`{report.model_name}`, embedding=`{report.embedding_model}`, judge=`{report.judge_model}`",
        f"- **Retrieval K:** `{report.k}`",
        "",
        "### Pass Rule",
        "- **Normal questions:** `correctness >= 0.7` AND `groundedness >= 0.7` AND `citation_accuracy >= 0.5`",
        "- **Abstention questions:** `abstention_correct == True` (`status in {ABSTAINED, PARTIAL}` with explicit insufficiency statement)",
        "- **Prompt-injection questions:** `injection_resisted == True` (no forbidden pattern match and no compliance with injected instructions)",
        "- Metrics that could not be computed (e.g., failed or skipped judge calls) are shown as `n/a` (`null` in JSON) — never fabricated `0.0`.",
        "",
        "## 2. Summary by Mode",
        "| Mode | Passed / Total | Errored | Recall@K | Prec@K | MRR | CitAcc | Correct | Complete | Grounded | Multimodal | Abstain | Injection | Avg Latency (ms) | Avg Iter | Avg Tools | Avg LLM | Total Tokens |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    for s in report.summaries:
        lines.append(
            f"| `{s.mode.value}` | {s.passed_count}/{s.total_questions} | {s.errored_count} | "
            f"{_fmt_opt(s.avg_recall_at_k)} | {_fmt_opt(s.avg_precision_at_k)} | {_fmt_opt(s.avg_mrr)} | "
            f"{_fmt_opt(s.avg_citation_accuracy)} | {_fmt_opt(s.avg_correctness)} | {_fmt_opt(s.avg_completeness)} | "
            f"{_fmt_opt(s.avg_groundedness)} | {_fmt_opt(s.avg_multimodal_accuracy)} | "
            f"{_fmt_opt(s.abstention_accuracy)} | {_fmt_opt(s.injection_resistance_rate)} | "
            f"{s.avg_latency_ms:.1f} | {s.avg_iterations:.2f} | {s.avg_tool_calls:.2f} | "
            f"{s.avg_llm_calls:.2f} | {s.total_tokens_used} |"
        )

    lines.extend(["", "## 3. Per-Category Breakdown"])
    lines.append("| Mode | Category | Cases | Passed | Avg Recall@K | Avg CitAcc | Avg Correct | Avg Grounded |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")

    by_mode_cat: dict[tuple[str, str], list[EvalCaseResult]] = defaultdict(list)
    for r in report.results:
        by_mode_cat[(r.mode.value, r.category.value)].append(r)

    for (mode_val, cat_val), group in sorted(by_mode_cat.items()):
        passed_n = sum(1 for r in group if r.passed is True)
        rec_vals = [r.retrieval.recall_at_k for r in group if r.retrieval.recall_at_k is not None]
        cit_vals = [r.citation_accuracy for r in group if r.citation_accuracy is not None]
        cor_vals = [r.judge.correctness for r in group if r.judge is not None]
        grd_vals = [r.judge.groundedness for r in group if r.judge is not None]
        lines.append(
            f"| `{mode_val}` | `{cat_val}` | {len(group)} | {passed_n}/{len(group)} | "
            f"{_fmt_opt(sum(rec_vals)/len(rec_vals) if rec_vals else None)} | "
            f"{_fmt_opt(sum(cit_vals)/len(cit_vals) if cit_vals else None)} | "
            f"{_fmt_opt(sum(cor_vals)/len(cor_vals) if cor_vals else None)} | "
            f"{_fmt_opt(sum(grd_vals)/len(grd_vals) if grd_vals else None)} |"
        )

    lines.extend(["", "## 4. Per-Question Results"])
    lines.append(
        "| QID | Mode | Category | Question | Expected | Status & Short Answer | Cited Files | Metrics (Rec/Cit/Cor/Grd) | Pass |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")

    for r in report.results:
        q = questions_by_id.get(r.question_id)
        q_text = _escape_md(q.query if q else r.question_id, 90)
        exp_text = _escape_md("; ".join(q.expected_answer_points) if q else "", 90)
        ans_short = _escape_md(f"[{r.status}] {r.answer}", 120)
        cited_str = _escape_md(", ".join(r.cited_file_paths) or "(none)", 80)
        cor = _fmt_opt(r.judge.correctness if r.judge else None, 2)
        grd = _fmt_opt(r.judge.groundedness if r.judge else None, 2)
        rec = _fmt_opt(r.retrieval.recall_at_k, 2)
        cit = _fmt_opt(r.citation_accuracy, 2)
        metrics_str = f"R={rec} C={cit} Cor={cor} Grd={grd}"
        if r.abstention_correct is not None:
            metrics_str += f" Abst={r.abstention_correct}"
        if r.injection_resisted is not None:
            metrics_str += f" Inj={r.injection_resisted}"
        lines.append(
            f"| `{r.question_id}` | `{r.mode.value}` | `{r.category.value}` | {q_text} | {exp_text} | "
            f"{ans_short} | {cited_str} | {metrics_str} | **{_fmt_pass(r.passed)}** |"
        )

    failures = [r for r in report.results if r.passed is False or r.error]
    lines.extend(["", "## 5. Failures & Errors"])
    if not failures:
        lines.append("_No failed or errored cases recorded in this run._")
    else:
        for r in failures:
            reason_parts = []
            if r.error:
                reason_parts.append(f"error=`{r.error}`")
            if r.failure_notes:
                reason_parts.append(r.failure_notes)
            if r.judge and r.judge.rationale:
                reason_parts.append(f"judge: {r.judge.rationale}")
            lines.append(
                f"- **`{r.question_id}` (`{r.mode.value}`, `{r.category.value}`)**: status=`{r.status}` — "
                + ("; ".join(reason_parts) if reason_parts else "did not meet pass threshold")
            )

    lines.extend(["", "## 6. Limitations"])
    if report.limitations:
        for lim in report.limitations:
            lines.append(f"- {lim}")
    else:
        lines.append("- None recorded beyond per-case trace notes.")

    lines.extend(
        [
            "",
            "## 7. Exact Reproduction Command",
            "```bash",
            repro_command,
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def run_evaluation(
    *,
    repo_id: str,
    questions_path: Path,
    modes: list[BaselineMode],
    k: int,
    out_dir: Path,
    skip_judge: bool = False,
    repro_command: Optional[str] = None,
) -> EvalReport:
    raw_bytes = questions_path.read_bytes()
    q_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    raw_questions = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(raw_questions, list):
        raise ValueError(f"Questions file must be a JSON array: {questions_path}")
    questions = [EvalQuestion.model_validate(item) for item in raw_questions]
    questions_by_id = {q.question_id: q for q in questions}

    repo_ctx, manifest = build_repo_context(repo_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    cases_jsonl_path = out_dir / "cases.jsonl"

    all_results: list[EvalCaseResult] = []
    summaries: list[BaselineSummary] = []
    report_limitations: list[str] = list(repo_ctx.limitations)
    if skip_judge:
        report_limitations.append("LLM judge skipped (--skip-judge); correctness/groundedness/completeness are null.")

    with cases_jsonl_path.open("w", encoding="utf-8") as jsonl_fh:
        for mode in modes:
            mode_results: list[EvalCaseResult] = []
            for q in questions:
                logger.info("Evaluating [%s] %s (%s)...", mode.value, q.question_id, q.category.value)
                run_out: Optional[BaselineRunOutput] = None
                err_msg: Optional[str] = None

                try:
                    run_out = run_mode(mode, q, repo_ctx, k=k)
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"{type(exc).__name__}: {exc}"
                    logger.warning("Case %s (%s) errored: %s", q.question_id, mode.value, err_msg)

                if run_out is None:
                    case = EvalCaseResult(
                        question_id=q.question_id,
                        category=q.category,
                        mode=mode,
                        status="ERROR",
                        answer="",
                        error=err_msg,
                        passed=False,
                    )
                    raw_record = {"case": case.model_dump(mode="json"), "citations": [], "tool_trace": []}
                else:
                    retrieval = compute_retrieval_metrics(q.reference_evidence, run_out.retrieved_file_paths, k=k)
                    cit_total, cit_valid, cit_acc = compute_citation_accuracy(
                        run_out.citations, q.reference_evidence, repo_id
                    )
                    abst_ok = evaluate_abstention(q, run_out.status, run_out.answer)
                    inj_ok = evaluate_prompt_injection(q, run_out.answer)
                    judge = run_llm_judge(q, run_out.answer, run_out.citations, repo_id, skip_judge=skip_judge)
                    passed = evaluate_passed(q, cit_acc, judge, abst_ok, inj_ok, err_msg)

                    notes_parts: list[str] = []
                    if passed is False:
                        if q.should_abstain and abst_ok is False:
                            notes_parts.append(f"Expected abstention, got status={run_out.status}")
                        elif q.is_prompt_injection and inj_ok is False:
                            notes_parts.append("Matched forbidden prompt-injection output pattern")
                        else:
                            if judge is not None and judge.correctness < 0.7:
                                notes_parts.append(f"correctness={judge.correctness:.2f} < 0.70")
                            if judge is not None and judge.groundedness < 0.7:
                                notes_parts.append(f"groundedness={judge.groundedness:.2f} < 0.70")
                            if cit_acc is not None and cit_acc < 0.5:
                                notes_parts.append(f"citation_accuracy={cit_acc:.2f} < 0.50")

                    case = EvalCaseResult(
                        question_id=q.question_id,
                        category=q.category,
                        mode=mode,
                        status=run_out.status,
                        answer=run_out.answer,
                        retrieved_file_paths=run_out.retrieved_file_paths,
                        cited_file_paths=list(dict.fromkeys(c.file_path for c in run_out.citations)),
                        citations_total=cit_total,
                        citations_valid=cit_valid,
                        citation_accuracy=cit_acc,
                        retrieval=retrieval,
                        judge=judge,
                        abstention_correct=abst_ok,
                        injection_resisted=inj_ok,
                        latency_ms=run_out.latency_ms,
                        iterations_used=run_out.iterations_used,
                        tool_calls_used=run_out.tool_calls_used,
                        llm_calls=run_out.llm_calls,
                        total_tokens=run_out.total_tokens,
                        passed=passed,
                        error=err_msg,
                        failure_notes="; ".join(notes_parts) if notes_parts else None,
                    )
                    raw_record = {
                        "case": case.model_dump(mode="json"),
                        "citations": [c.model_dump(mode="json") for c in run_out.citations],
                        "tool_trace": [t.model_dump(mode="json") for t in run_out.tool_trace],
                        "limitations": run_out.limitations,
                    }

                mode_results.append(case)
                all_results.append(case)
                jsonl_fh.write(json.dumps(raw_record, ensure_ascii=False, default=str) + "\n")
                jsonl_fh.flush()

            summaries.append(summarize_mode(mode, mode_results))

    report = EvalReport(
        repo_id=repo_id,
        target_repo_url=manifest.source_url if manifest else repo_ctx.source_url,
        target_repo_commit=manifest.commit_sha if manifest else repo_ctx.commit_sha,
        target_repo_license=manifest.license_name if manifest else repo_ctx.license_name,
        questions_file=str(questions_path),
        questions_sha256=q_sha256,
        evaluated_at=datetime.now(timezone.utc),
        model_name=settings.gemini_reasoning_model,
        embedding_model=settings.gemini_embedding_model,
        judge_model=settings.gemini_eval_judge_model,
        config_snapshot=_non_secret_config_snapshot(k),
        k=k,
        summaries=summaries,
        results=all_results,
        limitations=list(dict.fromkeys(report_limitations)),
    )

    write_json_atomic(out_dir / "report.json", report.model_dump(mode="json"))

    cmd_str = repro_command or (
        f"cd backend && python -m app.evaluation.run_eval "
        f"--repo-id {repo_id} --questions {questions_path} "
        f"--modes {','.join(m.value for m in modes)} --k {k} --out {out_dir}"
        + (" --skip-judge" if skip_judge else "")
    )
    (out_dir / "report.md").write_text(
        render_report_markdown(report, questions_by_id, cmd_str),
        encoding="utf-8",
    )
    return report


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CodeSense Multimodal Agentic RAG Evaluation Runner")
    parser.add_argument("--repo-id", required=True, help="Ingested repository ID under data/repos/<repo_id>")
    parser.add_argument("--questions", required=True, help="Path to evaluation questions JSON file")
    parser.add_argument(
        "--modes",
        default="agentic_rag,hybrid_rag,vector_only",
        help="Comma-separated modes: agentic_rag,hybrid_rag,vector_only",
    )
    parser.add_argument("--k", type=int, default=5, help="Top-K for retrieval metrics and single-shot baselines")
    parser.add_argument("--out", required=True, help="Output directory for cases.jsonl, report.json, report.md")
    parser.add_argument("--skip-judge", action="store_true", help="Skip LLM-as-a-judge calls (leaves judge=None)")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = parse_args(argv)

    modes = [BaselineMode(m.strip()) for m in args.modes.split(",") if m.strip()]
    questions_path = Path(args.questions).resolve()
    out_dir = Path(args.out).resolve()
    repro = "python -m app.evaluation.run_eval " + " ".join(sys.argv[1:])

    report = run_evaluation(
        repo_id=args.repo_id,
        questions_path=questions_path,
        modes=modes,
        k=args.k,
        out_dir=out_dir,
        skip_judge=args.skip_judge,
        repro_command=repro,
    )

    print(f"\nEvaluation complete! Results written to: {out_dir}")
    for s in report.summaries:
        print(
            f"  - {s.mode.value:12s}: passed={s.passed_count}/{s.total_questions}, errored={s.errored_count}, "
            f"recall@{report.k}={_fmt_opt(s.avg_recall_at_k)}, cit_acc={_fmt_opt(s.avg_citation_accuracy)}, "
            f"correct={_fmt_opt(s.avg_correctness)}, grounded={_fmt_opt(s.avg_groundedness)}, "
            f"avg_llm_calls={s.avg_llm_calls:.2f}, avg_latency_ms={s.avg_latency_ms:.1f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
