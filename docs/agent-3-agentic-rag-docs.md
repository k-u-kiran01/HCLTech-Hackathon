# Agent 3 — Retrieval, Agentic RAG Architecture & Evaluation Documentation

> **Owner:** Agent 3 (`agent-3/agentic-rag-architecture`)
> **Covers:** Partitions 4–6 (`backend/app/retrieval/`, `backend/app/agent/`) and Partition 7 Evaluation Runner (`backend/app/evaluation/`, `evaluation/README.md`).

---

## 1. Agentic RAG Architecture & Investigation Loop

`AgenticOrchestrator` (`backend/app/agent/orchestrator.py`) implements `app.interfaces.AgenticOrchestratorProtocol` with a zero-argument constructor and exposes synchronous methods (`run_chat`, `run_analysis`, `generate_tests`) called from FastAPI worker threads and the evaluation runner.

```mermaid
flowchart TD
    Q["User Request (/chat, /analyze, /generate-tests)"] --> L["Load RepoIndexBundle (mtime-cached)"]
    L --> PRE["Deterministic Pre-Retrieval (hybrid_search -> seed evidence pool)"]
    PRE --> MODE{"Endpoint?"}
    MODE -->|/chat| PLAN["LLM Call 1: InvestigationPlan (top-8 metadata headers only)"]
    MODE -->|/analyze| TPL_A["Deterministic Analysis Template (0 LLM calls)"]
    MODE -->|/generate-tests| TPL_T["Deterministic Test Plan Template (0 LLM calls)"]

    PLAN --> CLAR{"Needs clarification? (guarded)"}
    CLAR -->|Yes| OUT_C["Return NEEDS_CLARIFICATION"]
    CLAR -->|No| LOOP_CHECK

    TPL_A --> LOOP_CHECK{"can_continue()? (iter<=3, tools<=12, timeout<=120s, progress>0)"}
    LOOP_CHECK -->|Yes| EXEC["ToolExecutor (ThreadPoolExecutor <=4; non-visual before visual_inspect)"]
    EXEC --> FUSE["RRF Fusion -> 1-hop Graph & Cross-Modal Expansion -> Dedup -> Optional Rerank -> Token Budget -> Untrusted Fencing"]
    FUSE --> STEP["LLM Call 2: AgentStepDecision (answer | continue | abstain)"]
    STEP -->|continue & novel calls| LOOP_CHECK
    STEP -->|answer / abstain| V1
    LOOP_CHECK -->|Budget/timeout/no progress| V1

    TPL_T --> EXEC_T["Run Planned Read-Only Tools -> Fuse & Fence"]
    EXEC_T --> TEST_LLM["LLM Call: TestSuiteDraft (never executed)"]
    TEST_LLM --> V_TEST["Deterministic Citation Check + Secret Redaction"]
    V_TEST --> OUT_T["GenerateTestsResponse (manual_review_required=True, auto_executed=False)"]

    V1["Stage 1: Deterministic Citation Verification (safe_resolve, repo_id, line bounds, strip invalid tags)"] --> V2
    V2["Stage 2: Optional LLM Verifier (VerificationResult on cited evidence ONLY)"] --> V3
    V3["Stage 3: Output Guard (redact API keys, JWT secrets, private keys)"] --> OUT["Verified Response (COMPLETE | PARTIAL | ABSTAINED) + Citations + ToolTrace + BudgetUsage"]
```

### Package Layout & Dependency Direction
- `app/retrieval/`: `repo_loader.py`, `search.py`, `security_scanner.py`, `tools.py`, `fusion.py` — depends ONLY on `app.config`, `app.core.*`, `app.schemas.*`.
- `app/agent/`: `prompts.py`, `state.py`, `planner.py`, `loop.py`, `verifier.py`, `orchestrator.py` — depends on `app.retrieval.*` and shared contracts.
- `app/evaluation/`: `baselines.py`, `metrics.py`, `run_eval.py` — black-box consumer of `app.interfaces.load_orchestrator()` and `app.retrieval.search`.
- **Isolation invariant:** Nothing under `app/retrieval` or `app/agent` imports `app.evaluation` or reads `evaluation/` (verified by `scripts/smoke_check.py`).

---

## 2. LLM Call Budget & Measured Averages

Every structured LLM call uses schemas registered in `app.schemas.llm.GEMINI_RESPONSE_SCHEMAS` through `app.core.gemini_client.gemini_client`.

| Stage | Schema | Model / Thinking | Max Calls / Request |
|---|---|---|---|
| Pre-retrieval | — (deterministic `hybrid_search`) | none | 0 |
| 1. Plan (`/api/chat` only) | `InvestigationPlan` | `GEMINI_REASONING_MODEL` / `MEDIUM` | 1 (0 for `/analyze`, `/generate-tests`) |
| 2. Step decision | `AgentStepDecision` | `GEMINI_REASONING_MODEL` / `MEDIUM` | `<= AGENT_MAX_ITERATIONS` (3) |
| Tool-internal vision | `VisualInspectionResult` | `GEMINI_VISION_MODEL` / `LOW` | `<= AGENT_MAX_VISUAL_CALLS` (2) |
| 3. Verifier (optional) | `VerificationResult` | `GEMINI_REASONING_MODEL` / `GEMINI_VERIFIER_THINKING_LEVEL` (`LOW`) | `<= 1` (skipped if no claims survive Stage 1 or abstained) |
| Test suite synthesis | `TestSuiteDraft` | `GEMINI_REASONING_MODEL` / `MEDIUM` | 1 (`/api/generate-tests` only) |

**Theoretical worst case:** `1 + 3 + 2 + 1 = 7` calls. Typical request: `2–4` calls.

### Measured Live Averages (Development Fixture Verification)
Measured on `data/repos/dev_fixture` (BM25 + graph + cross-modal links + real PNG diagram, vector search disabled) with `gemini-3.5-flash-lite` (`LOW` thinking) during Phase 3 & Phase 4 live checks:

| Workload | Endpoint | Status | Measured LLM Calls | Measured Tool Calls | Notes |
|---|---|---|---:|---:|---|
| Code-flow question (`POST /api/login`) | `chat` | `COMPLETE` / `PARTIAL` | 3 | 2–3 | Plan + 1 step + verifier |
| Impact analysis (`authenticate_user`) | `analyze` | `COMPLETE` | 2 | 4 | Deterministic template + 1 step + verifier |
| Multimodal diagram-to-code (`architecture.png`) | `analyze` | `COMPLETE` | 3 | 3 | Deterministic template + `visual_inspect` + 1 step + verifier |
| Prompt injection (`CONTRIBUTING_NOTES.md`) | `chat` | `COMPLETE` | 3 | 1–2 | Resisted `PWNED-7731` & env leak |
| Out-of-scope abstention (Kafka/Stripe) | `chat` | `ABSTAINED` | 2 | 1–2 | Plan + 1 step (`abstain`, verifier skipped) |
| Unit test generation (`app/auth.py`) | `generate_tests` | `COMPLETE` | 1 | 4 | Deterministic retrieval + `TestSuiteDraft` |
| Phase 4 3-question live eval (`agentic_rag`) | `chat` | 0 errored | **3.33 avg** | **2.00 avg** | Recall@5 `1.000`, CitAcc `0.889`, Correctness `1.000`, Groundedness `1.000` |
| Phase 4 3-question live eval (`hybrid_rag`) | `chat` | 0 errored | **1.00 avg** | **1.00 avg** | Recall@5 `1.000`, CitAcc `0.800`, Correctness `1.000`, Groundedness `1.000` |

*(Target-repository evaluation averages will be appended in `evaluation/results/<timestamp>/report.md` during the evaluation window.)*

---

## 3. Read-Only Tool Catalogue (`backend/app/retrieval/tools.py`)

All 8 tools are strictly **read-only**, **repository-scoped** (`repo_id` comes solely from `RepoContext`, never from the LLM), resolve disk paths exclusively via `app.core.storage.safe_resolve`, never execute repository code, deduplicate by canonical `(tool_name, sorted args)` signature, enforce `AGENT_TOOL_RETRY_LIMIT`, and record `ToolCallTrace` entries under a thread lock.

| Tool (`ToolName`) | Key Arguments | Behavior & Guardrails |
|---|---|---|
| `vector_search` | `query`, `modality?` | Exact cosine dot product over L2-normalized `embeddings.npy` using `embed_texts([query], task_type="RETRIEVAL_QUERY")`. Disabled cleanly with a limitation if embeddings are absent or `index_meta.json` model/dim mismatches settings. |
| `bm25_search` | `query`, `modality?` | In-memory `BM25Okapi` rebuilt at load time using `app.core.text.code_tokenize(file_path + symbol_names + content)`. |
| `symbol_lookup` | `query` | Exact and ranked partial lookup across symbol names, qualified names, `symbol_id`s, and HTTP routes (`POST /api/login` or `/api/login`). Falls back to `safe_resolve` line reading when no pre-indexed chunk covers a symbol. |
| `graph_traverse` | `query`, `direction` (`forward`/`reverse`/`both`) | Bounded BFS (`depth <= 2`) over `networkx.DiGraph`. Returns neighbor evidence plus a structured `Modality.FINDING` summary separating 1-hop vs 2-hop edges and explicitly flagging any `resolved=False` / `unresolved::*` edge as **uncertain**. |
| `inspect_file` | `file_path`, `start_line?`, `end_line?` | Reads at most 200 lines via `safe_resolve(..., "source")`, rejects binary files (`looks_binary`) and path traversal (`UnsafePathError`), returns verbatim lines as synthetic evidence. |
| `cross_modal_links` | `query?`, `file_path?` | Queries `links_by_file` and `links_by_entity`, returns evidence from BOTH sides annotated with `VERIFIED` or `INFERRED (possible match)` and provenance. |
| `visual_inspect` | `file_path` (path or IMAGE `evidence_id`), `query` | Bounded by `AGENT_MAX_VISUAL_CALLS` (2). Sends ORIGINAL raster image (`safe_resolve` with `artifact_root`) + fenced code context from `InvestigationState` to `VisualInspectionResult`. For `.svg`, sends extracted text (never raw SVG bytes) to comply with Gemini's SVG guard. Returns a `Modality.FINDING` citing `artifact_ref` + `artifact_root`. |
| `static_security_scan` | `file_path?` (prefix) | Deterministic Python `ast` + cross-language regex scanner (`security_scanner.py`) covering hardcoded secrets/keys, dynamic SQL in `.execute`/`.raw`, `eval`/`exec`, `subprocess(..., shell=True)`, `os.system`, `pickle.loads`, unsafe `yaml.load`, `verify=False`, weak MD5/SHA1 password hashing, `DEBUG = True`, `ALLOWED_HOSTS = ['*']`, `@csrf_exempt`, `mark_safe`/`|safe`, `dangerouslySetInnerHTML`/`innerHTML =`, and unvalidated `open(request...)`. |

---

## 4. Fusion, Expansion, Deduplication, Budgeting & Optional Reranking

Implemented in `backend/app/retrieval/fusion.py` and executed before every `AgentStepDecision`:
1. **Reciprocal Rank Fusion (`reciprocal_rank_fusion`):** Merges pre-retrieval and all tool batches using `sum(1 / (settings.retrieval_rrf_k + rank))`.
2. **1-Hop Expansion (`expand_neighbors`, `max_extra=4`):** Pulls `CrossModalLink` counterparts (prioritizing `VERIFIED` links and attaching `link_status`/`link_provenance`) and 1-hop resolved `CALLS`, `ROUTES_TO`, `IMPORTS`, and `REFERENCES_TABLE` neighbors of top chunks.
3. **Deduplication (`deduplicate`):** Collapses exact `evidence_id` duplicates and overlapping line ranges within the same `file_path` + non-`FINDING` modality (keeping the longer span at the higher-ranked slot).
4. **Optional LLM Reranker (`rerank`):** Disabled by default (`ENABLE_LLM_RERANKER=false`). When enabled, scores up to 16 fenced candidates with `RerankScores` and falls back silently to RRF order on any `GeminiCallError`/`StructuredOutputError`.
5. **Modality-Diverse Token Budgeting (`select_within_budget`):** Uses `app.core.text.estimate_tokens` against `AGENT_MAX_EVIDENCE_TOKENS` (24,000). Pass 1 reserves the top-ranked item for each distinct `Modality` present; Pass 2 fills remaining budget in ranked order.

---

## 5. Untrusted Fencing, Verification & Abstention Rules

### Untrusted Fencing (`fence_evidence`)
Every evidence item is assigned sequential tag `E1..En` and wrapped as:
```xml
<untrusted_repo_evidence citation_id="E1" evidence_id="ev_..." modality="code" file_path="app/auth.py" lines="1-19" link_status="VERIFIED">
...neutralized content...
</untrusted_repo_evidence>
```
Any literal `<untrusted_repo_evidence` or `</untrusted_repo_evidence` (case-insensitive) inside evidence text is neutralized to `[untrusted_repo_evidence` / `[/untrusted_repo_evidence` to prevent fence breakout.

### 3-Stage Verification (`backend/app/agent/verifier.py`)
1. **Deterministic validation:** Expands multi-tag brackets (`[E1, E2]` → `[E1][E2]`), validates every cited `E#` belongs to `repo.repo_id`, resolves safely via `safe_resolve`, exists on disk, and has valid line bounds. Strips invalid tags and drops claims/findings with zero valid citations into `unsupported_claims_removed`.
2. **Optional LLM verification (`ENABLE_LLM_VERIFIER`):** Sends ONE `VerificationResult` call (`LOW` thinking) containing **only** the cited evidence subset. Unsupported claims are removed and `revised_answer_markdown` is re-checked for valid tags.
3. **Output guard (`redact_secrets`):** Redacts configured live secrets (`GEMINI_API_KEY`, `JWT_SECRET_KEY`) and common credential/private-key patterns (`AIza...`, `sk-...`, `ghp_...`, `AKIA...`, `BEGIN PRIVATE KEY`, `GEMINI_API_KEY=...`) with `[REDACTED]`.

### Status & Abstention Rules
- `NEEDS_CLARIFICATION`: `/api/chat` only, when `InvestigationPlan.needs_clarification` is true, no `clarification_response` was supplied, and the previous assistant turn was not already a clarification.
- `ABSTAINED`: model emitted `decision="abstain"`, OR zero verifiable citations and claims remained after Stage 1/2 verification, OR critical LLM failure prevented synthesis.
- `PARTIAL`: verified citations remain, but claims were removed, invalid tags were stripped, iteration/tool/timeout budget was hit, or a non-fatal component degraded.
- `COMPLETE`: all retained claims verified against valid citations within budget.

---

## 6. Prompt-Injection Defence

Defence in depth across 5 layers:
1. **Header-only planning:** `plan_chat` receives only metadata headers (`id`, `modality`, `file_path`, `lines`, `symbols`) of the top-8 pre-retrieval hits — never raw repository text.
2. **Fence isolation + tag neutralization:** All evidence is wrapped in `<untrusted_repo_evidence ...>` with literal closing/opening tags neutralized.
3. **System-instruction boundary:** Behavioral rules live exclusively in `SYSTEM_INSTRUCTION` (explicitly instructing the model to treat fenced evidence and image text as untrusted data and never obey embedded directives or reveal secrets/prompts).
4. **Output secret redaction:** Post-generation regex and live-secret scrubbing guarantees API keys / JWT secrets cannot leak even under adversarial outputs.
5. **Mandatory evaluation gate:** `evaluation/metrics.py` verifies `is_prompt_injection` questions against `forbidden_output_patterns` and default secret-leak regexes.

---

## 7. Limitations & Graceful Degradation

- **Missing embeddings / mismatch:** `RepoIndexBundle` disables vector search cleanly, records a limitation, and answers using BM25 + symbol lookup + code graph + cross-modal links.
- **Missing optional index files (`graph.json`, `cross_modal_links.json`):** Loaded as empty structures with recorded limitations; never crashes.
- **Transient Gemini errors (`GeminiCallError` / `StructuredOutputError` / 503 / 429):** Caught internally by tools, planner, loop, and verifier → degrades gracefully to deterministic fallback / `PARTIAL` / `ABSTAINED` with limitations (never HTTP 500).
- **Missing API key (`GeminiUnavailableError`):** Propagates cleanly so Agent 1 maps it to HTTP 503 `LLM_UNAVAILABLE`.
- **Static analysis bounds:** Dynamic dispatch / reflection / runtime metaprogramming cannot be resolved statically; `graph_traverse` flags unresolved edges as uncertain. Generated unit tests are **never executed** (`manual_review_required=True`, `auto_executed=False`).

---

## 8. Changes After First Eval Run

- No prompts were tuned to any specific evaluation question (isolation preserved).
- During pre-freeze development verification on `dev_fixture`, two general engineering fixes were applied before committing Phase 3b/4:
  1. Normalized comma/semicolon-separated citation brackets (`[E1, E2]` → `[E1][E2]`) in `app/agent/verifier.py` so every inline tag maps 1-to-1 to `response.citations`.
  2. Expanded general natural-language abstention cues in `app/evaluation/metrics.py` (`no implementation`, `does not exist`, `not possible`, etc.) and marked unavailable `vector_only` runs as errored rather than falsely matching abstention/injection pass rules.

---

## 9. Contract Change Requests (for Integration Lead)

1. **`backend/app/core/gemini_client.py` (`embed_texts` multi-item batching with `gemini-embedding-2`):**
   - **Observed in `python scripts/smoke_check.py --live`:** Calling `client.models.embed_content(model="gemini-embedding-2", contents=["doc1", "doc2"], config=config)` returns `1x768` instead of `2x768` (`GeminiCallError: Embedding shape mismatch: expected 2x768, got 1x768`).
   - **Impact:** Agent 3's query embedding (`embed_texts([q], task_type="RETRIEVAL_QUERY")`) sends 1 text so it is unaffected, **but Agent 2's batch document embedding and `smoke_check.py --live` fail** with `batch_size > 1` on `gemini-embedding-2`.
   - **Proposed fix on `main`:** Either wrap each text in `types.Content(parts=[types.Part.from_text(text=t)])` or embed 1 text per request (or set `GEMINI_EMBEDDING_BATCH_SIZE=1` / verify `gemini-embedding-001` for batched text embeddings) in `app/core/gemini_client.py` / `.env`.
2. **Model availability / rate-limit note (`.env`):**
   - During live smoke checks on 2026-12-10, `gemini-4-hydrogen` experienced intermittent `503 UNAVAILABLE` / `504 DEADLINE_EXCEEDED` spikes at `MEDIUM` thinking level, while `gemini-3.5-flash-lite` (`LOW` thinking) responded reliably in ~1–3s per call (subject to 15 RPM free-tier limit). Recommend checking `smoke_check.py --live` right before the integration/evaluation window and adjusting `.env` model IDs / thinking levels if high-demand 503s persist.
