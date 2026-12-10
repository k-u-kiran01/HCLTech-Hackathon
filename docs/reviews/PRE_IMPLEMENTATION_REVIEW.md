# CodeSense — Pre-Implementation Review

Date: 2026-12-10 · Scope: problem statement, `docs/architecture.puml`, the four agent guides, README, requirements,
shared schemas/config/interfaces/Gemini client. Work division kept as in the original artifacts (Agents 1–4).
Gemini was **not** called (keys to be added later); SDK behaviour was verified offline against the installed google-genai 3.8.0.

## 1. Verdict: **READY** (with conditions)

Agents can start now from the corrected contracts. Two conditions before specific phases are "done":
1. `.env` key in place and `cd backend && python scripts/smoke_check.py --live` passing (model IDs, embeddings, structured
   output, vision) before Agent 2 Phase 2 and Agent 3 Phase 3 are signed off.
2. Target repository pinned in `evaluation/TARGET_REPO.md` by T+0:30 and `evaluation/questions.json` committed by T+1:45.

Offline smoke check: 8/8 passed (imports, Gemini-schema compatibility, enum round-trip, tokenizer/path sandbox, real SQLite
file, loaders, routes [pending Agent 1], evaluation isolation).

## 2. Critical issues found and corrected

| # | Issue | Impact | Fix |
|---|---|---|---|
| 1 | `ToolCallRequest.arguments: dict[str, Any]` was meant to be a Gemini `response_schema` (planner/reasoner tool calls). **Reproduced offline:** the SDK rejects it in Developer-API mode (`additionalProperties`). | Planner/reasoner would fail on first real call; mocks would hide it (repeat of practice-run failure). | New `app/schemas/llm.py` with flat LLM-only schemas (`LLMToolCall`, `InvestigationPlan`, `AgentStepDecision`, `VerificationResult`, `VisualInspectionResult`, `CrossModalResolution`, `TestSuiteDraft`, `RerankScores`, `JudgeVerdict`) + `GEMINI_RESPONSE_SCHEMAS` checked by `GeminiClient.check_schema_compatible` in the smoke check. |
| 2 | Async SQLAlchemy + aiosqlite, with a status callback writing SQLite from the ingestion worker thread; `status.json` written by two agents. | Event-loop/greenlet failures and dual-writer races (practice-run "DB init" failures). | Sync SQLAlchemy + stdlib sqlite3 (legacy URL auto-normalized), callback uses its own Session, DB is the only status store; exact tables/relationships/enum storage specified; smoke check asserts real tables. |
| 3 | `try/except ImportError` stub fallback. | A real bug or missing dependency in Agent 2/3 code would silently run stubs during the demo. | `load_ingestion_pipeline()/load_orchestrator()` in `interfaces.py`: fall back only when the module itself is absent; `/api/health` reports `real`/`stub`. |
| 4 | `repo_metadata: dict` in the orchestrator protocol; free-text `status: str` fields. | Undocumented cross-module assumptions; enum/string mismatches between backend and frontend. | Typed `RepoContext`; `ResponseStatus` enum; `ErrorCode` + `ErrorResponse` (422 included) ; enums serialized as values (round-trip checked). |
| 5 | Agent 3 was told to "replicate" Agent 2's tokenizer; BM25 pickled across agents; path containment implemented 3 times; sequential `ev_00001` IDs. | Tokenizer drift breaks BM25; IDs shift on re-ingest (eval not comparable); inconsistent sandboxing. | Shared `core/text.py` (`code_tokenize`), `core/storage.py` (`safe_resolve`, stable hash IDs, atomic JSON, index file names), `core/file_types.py` (one classifier for Agents 1 and 2). BM25 rebuilt at load — no pickle. |
| 6 | `evaluation/results/` was gitignored. | Mandatory evaluation outputs would never be submitted. | `.gitignore` now commits results; ignores only scratch runs, the cloned target repo and ZIPs. |
| 7 | README was UTF-16 (git showed it as binary). | Broken diffs/rendering for judges and agents. | Converted to UTF-8 and updated. |
| 8 | Judge failures defaulted to 0.0 scores; no commit/licence/questions hash in the report; same agent wrote the pipeline and the answer key. | Fabricated-looking metrics, weak reproducibility, eval-set leakage. | Optional metrics (`None` when not computed), reproducibility fields, `human_verdict`; answer key owned by the human Integration Lead, smoke check enforces that the pipeline never imports evaluation code. |
| 9 | Security gaps: `git clone` could hang on credential prompts and follow symlinks; artifact endpoint could serve repo HTML/SVG with active content; Markdown answers could render raw HTML; bcrypt silently truncates > 72 bytes. | Hung workers, XSS from untrusted repos, auth edge cases. | `GIT_TERMINAL_PROMPT=0`, `core.symlinks=false`, `safe_resolve` after symlink resolution; `nosniff` + `CSP: sandbox`, non-image files as `text/plain`; no `rehype-raw`; password max 72. |
| 10 | No prompt-injection fixture, no log/test-output source, no target repository chosen. | Mandatory evaluation categories not coverable. | `evaluation/fixtures/overlay/docs/CONTRIBUTING_NOTES.md` (injection), synthetic-log procedure, `questions.template.json` (17 schema-valid questions in every required category, 3 multimodal), `TARGET_REPO.md` checklist. |

## 3. Architectural improvements (and why)
- **LLM calls cut from up to ~16 to typical 3–4 (worst case 7):** reasoner and generator merged into one `AgentStepDecision`
  per iteration (answer/continue/abstain); planner only for chat (deterministic templates for `/analyze` and `/generate-tests`);
  verifier is one optional LOW-thinking call that sees only cited evidence; no repair re-loop. Iterations 4→3, tool calls 16→12.
- **Grounded planning:** deterministic hybrid pre-retrieval feeds the planner real symbol/file headers, so entities map to
  code that actually exists.
- **Stronger code-awareness for little cost:** framework route extraction (FastAPI/Flask/Django) and ORM table symbols →
  `ROUTES_TO`/`DEFINES` edges; unresolved calls kept as explicit uncertain edges.
- **Genuine cross-modal reasoning:** new `cross_modal_links` tool; `visual_inspect` re-reads the original image with
  fenced code context; links from logs (stack frames), API specs (routes) and SQL (tables) as well as diagrams;
  `VERIFIED` restricted to discriminating identifiers (generic words like "Database" can never be confirmed).
- **One vision call per image** (OCR + interpretation) instead of separate OCR/vision steps; SVG parsed deterministically;
  image-only PDF pages rendered and interpreted.
- **Simplified indexing:** exact numpy cosine instead of FAISS (removes a native dependency, same results at this scale);
  `index_meta.json` blocks query/document embedding mismatches; embedding cap with priority order; `include_paths` scoping.
- **Gemini client hardening:** timeouts, no retries on 4xx, structured-output parse retry then typed errors, SVG guard,
  thinking levels validated against the SDK enum, temperature left at model default, usage/call counting.
- **Graceful degradation everywhere:** embedding failure → BM25 + graph (`PARTIAL_READY`); LLM failure → `PARTIAL`/`ABSTAINED`;
  missing key → 503 `LLM_UNAVAILABLE`; server restart marks interrupted ingestions `FAILED`.
- **Frontend kept minimal** with an explicit out-of-scope list; the evidence inspector is the priority.

## 4. Files modified
Modified: `.env.example`, `.gitignore`, `README.md` (UTF-16 → UTF-8), `backend/requirements.txt`, `backend/app/config.py`,
`backend/app/interfaces.py`, `backend/app/core/__init__.py`, `backend/app/core/gemini_client.py`,
`backend/app/schemas/{__init__,auth,evaluation,evidence,graph,rag,repository}.py`, `docs/SHARED_CONTRACTS.md`,
`docs/architecture.puml`, `docs/agents/agent-{1,2,3,4}-*.md`.
Created: `backend/app/core/{storage,text,file_types}.py`, `backend/app/schemas/llm.py`, `backend/scripts/smoke_check.py`,
`evaluation/{questions.template.json, TARGET_REPO.md}`, `evaluation/fixtures/{README.md, overlay/docs/CONTRIBUTING_NOTES.md}`,
this review. `.env` was not touched.

## 5. Remaining risks and open blockers
1. **Model IDs unverified** (`gemini-4-hydrogen`, `gemini-embedding-2`): run `smoke_check.py --live` first; if a model rejects
   `thinking_level` set the level to empty, if the embedder rejects `task_type` set `GEMINI_EMBEDDING_USE_TASK_TYPE=false`.
   Server-side acceptance of the LLM schemas (beyond the SDK's offline check) is also only proven by `--live`.
2. **Target repository not chosen** — blocks the answer key. Pick a Python/Django repo whose diagrams/screenshots depict real
   modules; verify the visuals exist at the pinned commit; use `include_paths` to keep embedding within quota.
3. **Agent 3 is the critical path** (tools + loop + verifier + eval runner ≈ 4.5 h). If behind at T+3:30, drop the optional
   reranker and the vector-only baseline first; never drop the verifier's deterministic part or the evaluation runner.
4. **Rate limits/quota** for embeddings and the evaluation run (~150 calls for 3 modes × 17 questions + judge). Run
   `agentic_rag` first; add baselines if quota allows.
5. **Python 3.14** on this machine: native wheels may be missing. Use the installed Python 3.12 (`py -3.12 -m venv`).
6. **"Relevant tests"** for submission: test-light now; after freeze the Integration Lead can promote smoke checks and the
   Agent 1 robustness table into `backend/tests/` if time permits.
7. Log questions depend on a synthetic log unless the target repo ships real test output; the report must say so.

## 6. Final ownership and integration order
| Owner | Branch | Paths |
|---|---|---|
| Integration Lead (human) | `main` | shared contracts (`config.py`, `interfaces.py`, `core/`, `schemas/`), `smoke_check.py`, requirements, env template, README, architecture, evaluation answer key and fixtures |
| Agent 1 | `agent-1/backend-core` | `main.py`, `db/`, `auth/`, `acquisition/`, `api/` |
| Agent 2 | `agent-2/preprocessing-indexing` | `preprocessing/`, `indexing/` |
| Agent 3 | `agent-3/agentic-rag-architecture` | `retrieval/`, `agent/`, `evaluation/` runner, `evaluation/README.md`, `evaluation/results/` |
| Agent 4 | `agent-4/frontend-ui` | `frontend/` |

Before agents branch: commit these contract changes to `main`. Feature freeze T+4:45 → merge into `integration` in order
**Agent 1 → Agent 2 → Agent 3 → Agent 4**, running `smoke_check.py` (and `--live`) after each merge → ingest target ZIP + URL
→ evaluation T+5:45–7:00 → README/demo T+7:00–8:00 (≈ 40 % of time reserved for integration, evaluation and demo).
