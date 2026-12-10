# CodeSense — Shared Contracts & Parallel Integration Specification

> **Single source of truth for all 4 parallel agents.** The executable contract is the code in
> `backend/app/{config.py, interfaces.py, core/, schemas/}`. This document explains it; if they disagree, the code wins
> and the Integration Lead fixes the document.
> Problem statement = `CodeSense_Multimodal_Agentic_RAG_Hackathon_Problem_Statement.docx` (source of truth for requirements).

---

## 1. Ownership: every file has exactly one owner

| Owner | Branch | Owned paths (create/edit ONLY these) |
|---|---|---|
| **Integration Lead** (human coordinator) | `main` | `.env.example`, `.gitignore`, `README.md`, `docs/SHARED_CONTRACTS.md`, `docs/architecture.puml`, `docs/reviews/`, `backend/requirements.txt`, `backend/app/__init__.py`, `backend/app/config.py`, `backend/app/interfaces.py`, `backend/app/core/**`, `backend/app/schemas/**`, `backend/scripts/smoke_check.py`, **evaluation answer key**: `evaluation/questions.template.json`, `evaluation/questions.json`, `evaluation/TARGET_REPO.md`, `evaluation/fixtures/**` |
| **Agent 1** Backend core, auth, acquisition, API | `agent-1/backend-core` | `backend/app/main.py`, `backend/app/db/`, `backend/app/auth/`, `backend/app/acquisition/`, `backend/app/api/`, `docs/agent-1-backend-docs.md` |
| **Agent 2** Preprocessing & indexing | `agent-2/preprocessing-indexing` | `backend/app/preprocessing/`, `backend/app/indexing/`, `docs/agent-2-preprocessing-indexing-docs.md` |
| **Agent 3** Retrieval, agentic RAG & evaluation | `agent-3/agentic-rag-architecture` | `backend/app/retrieval/`, `backend/app/agent/`, `backend/app/evaluation/` (runner), `evaluation/README.md`, `evaluation/results/**`, `docs/agent-3-agentic-rag-docs.md` |
| **Agent 4** Frontend | `agent-4/frontend-ui` | `frontend/`, `docs/agent-4-frontend-docs.md` |

**Evaluation isolation.** The answer key (`questions.json`, expected points, reference evidence, fixtures) is written
by the Integration Lead (a human), not by the agent that builds the answering pipeline. Only `app.evaluation` reads it.

**Contract change protocol.** Agents never edit Integration-Lead files. If a contract is wrong, the agent writes the
proposed change in its docs file under "Contract change requests" and tells the Integration Lead, who commits the fix to
`main` (`chore(contracts): ...`); every agent then runs `git merge main` into its branch. No agent creates
"temporary copies" of shared models, tokenizers, ID helpers or path checks.

**Dependency direction (no cycles):** `schemas/config/core` ← `preprocessing` ← `indexing` ; `schemas/config/core` ← `retrieval` ← `agent` ;
`api` → `interfaces` loaders only. `api` never imports `indexing`/`agent` directly; `agent`/`retrieval` never import
`indexing`, `api`, `db` or `evaluation`; `evaluation` may import `agent`/`retrieval` (black-box use).

---

## 2. Shared executable modules (import, never re-implement)

| Module | Provides |
|---|---|
| `app.config.settings` | All env-driven settings + path helpers (`repo_source_dir`, `repo_artifacts_dir`, `repo_indexes_dir`, `repo_manifest_path`, `repo_index_file`, `resolved_database_url`) |
| `app.core.gemini_client.gemini_client` | `generate_text`, `generate_structured(prompt, Schema, images=...)`, `embed_texts`, `check_schema_compatible`; errors `GeminiUnavailableError`, `GeminiCallError`, `StructuredOutputError`; `LLMUsage` |
| `app.core.storage` | `safe_resolve(repo_id, rel_path, root)`, `normalize_rel_path`, `UnsafePathError`, `make_evidence_id`, `make_symbol_id`, `make_link_id`, `write_json_atomic`, `read_json`, index file-name constants |
| `app.core.text` | `code_tokenize` (the only BM25 tokenizer), `estimate_tokens` |
| `app.core.file_types` | `classify_file(rel_path, head) -> (FileCategory, language)`, `is_skipped_dir`, `is_secret_file`, `looks_binary` (Agent 1 manifest + Agent 2 dispatch/dev CLI) |
| `app.schemas.*` | API schemas (`auth`, `repository`, `rag`), data schemas (`evidence`, `graph`), `evaluation`, and **LLM response schemas (`llm`)** |
| `app.interfaces` | `IngestionPipelineProtocol`, `AgenticOrchestratorProtocol`, `StatusUpdateCallback`, stubs, `load_ingestion_pipeline()`, `load_orchestrator()`, `COMPONENT_STATUS` |

---

## 3. Disk layout (`DATA_DIR=./data`, gitignored)

```text
data/
├── codesense.db                         # Agent 1: SQLite (sync SQLAlchemy). SOLE source of truth for status.
└── repos/{repo_id}/
    ├── manifest.json                    # Agent 1 writes RepositoryManifest -> Agent 2 reads
    ├── source/                          # Agent 1 clones/extracts here. READ-ONLY for Agents 2 & 3.
    ├── artifacts/                       # Agent 2: rendered PDF pages / extracted PDF images / rasterized SVG
    └── indexes/                         # Agent 2 writes (atomic) -> Agent 3 reads (read-only)
        ├── evidence.json                # list[EvidenceObject]  (model_dump(mode="json"))
        ├── embeddings.npy               # float32 (N, dim), L2-normalized; row i <-> embedding_ids[i]
        ├── embedding_ids.json           # list[str] evidence_id (subset of evidence.json if capped)
        ├── index_meta.json              # IndexMeta {embedding_model, embedding_dim, embedded_count, ...}
        ├── graph.json                   # CodeGraphData
        └── cross_modal_links.json       # list[CrossModalLink]
```

Rules:
1. All `file_path` / `artifact_ref` values are POSIX repo-relative paths (`normalize_rel_path`). `artifact_root` says
   whether `artifact_ref` is under `source/` or `artifacts/`.
2. Vector search is exact cosine: `scores = embeddings @ query_vec` (numpy). No FAISS. Documents are embedded with
   `task_type="RETRIEVAL_DOCUMENT"`, queries with `"RETRIEVAL_QUERY"`. Agent 3 disables vector search (BM25 + graph only,
   limitation recorded) if `index_meta.embedding_model/dim` differ from current settings or files are missing.
3. BM25 is **not persisted**: Agent 3 builds `BM25Okapi` in memory from `evidence.json` with
   `code_tokenize(file_path + " " + " ".join(symbol_names) + " " + content)` and caches it per repo.
4. Agent 2 writes index files with `write_json_atomic` / `np.save` to a temp name then `os.replace`, so a reader never sees half files.
5. Index reload: Agent 3 caches a `RepoIndexBundle` per `repo_id` keyed by the `index_meta.json` mtime (re-ingest invalidates it).

### 3.1 IDs and citation formats
| ID | Format | Producer |
|---|---|---|
| `repo_id`, `user_id`, `conversation_id`, `message_id` | `uuid4().hex` (32 hex chars) | Agent 1 |
| `evidence_id` | `make_evidence_id(file_path, start_line, end_line, page_number, part, kind)` → `ev_<16 hex>` (stable across re-ingestion) | Agent 2 (Agent 3 for synthetic tool evidence, `kind="tool:<name>"`) |
| `symbol_id` | `make_symbol_id(file_path, qualified_name)` → `app/auth.py::AuthService.login` | Agent 2 |
| graph node ids | `symbol_id`, or the file path for module nodes, or `unresolved::<name>` | Agent 2 |
| `link_id` | `make_link_id(source, target, relation)` → `lnk_<16 hex>` | Agent 2 |
| `citation_id` | `E1, E2, ...` assigned per response in evidence order | Agent 3 |

Answer text cites inline as `[E1]`, `[E2][E5]`. Every `[E#]` in `answer`/`summary`/`target_behavior_explanation`/findings
MUST exist in `citations`; the verifier strips any that do not. `Citation.snippet` is a verbatim excerpt of the evidence
content (≤ 600 chars). Images cite `artifact_ref` + `artifact_root`; PDFs cite `page_number`; text files cite line ranges.

---

## 4. Python integration contracts

### 4.1 Agent 1 ↔ Agent 2 — ingestion
```python
from app.interfaces import load_ingestion_pipeline
pipeline = load_ingestion_pipeline()            # real IngestionPipeline() or stub (only if module absent)
health: HealthCheckResult = pipeline.run(manifest, status_callback=cb)   # SYNC, run in a worker thread
```
* Agent 1 owns acquisition (clone/extract), file discovery, filtering, classification and `manifest.json`;
  sets status `QUEUED → ACQUIRING` and passes the manifest. Agent 2 calls `cb(repo_id, PREPROCESSING, None, msg)`,
  `cb(repo_id, INDEXING, None, msg)` and finally `cb(repo_id, health.status, health, None)` and returns `health`.
* `cb` (Agent 1) opens its own short-lived SQLAlchemy `Session`, updates the `repositories` row, commits, and never raises.
  There is **no `status.json`**: the DB row is the only status store.
* Agent 2 never raises for per-file/per-component failures: it records `FailedFileRecord`s and returns `PARTIAL_READY`.
  `FAILED` only when zero evidence objects were produced. Embedding failure ⇒ BM25/graph still built ⇒ `PARTIAL_READY`.
  If Agent 2 raises anyway, Agent 1 records `FAILED` with the exception message.

### 4.2 Agent 1 ↔ Agent 3 — orchestrator
```python
from app.interfaces import load_orchestrator
orch = load_orchestrator()
orch.run_chat(request, conversation_id, history: list[ConversationTurn], repo: RepoContext) -> ChatResponse
orch.run_analysis(request, repo: RepoContext) -> AnalyzeResponse
orch.generate_tests(request, repo: RepoContext) -> GenerateTestsResponse
```
* Agent 1 has already authenticated the user, checked ownership and `status in {READY, PARTIAL_READY}` and built
  `RepoContext` from the DB row (+ `health.modalities`, `health.limitations`). Agent 3 trusts `repo.repo_id` and never
  reads the DB. `history` = last `AGENT_HISTORY_TURNS` turns, oldest first.
* Agent 3 catches `GeminiCallError`/`StructuredOutputError` internally and returns `PARTIAL`/`ABSTAINED` with a limitation;
  it lets `GeminiUnavailableError` propagate (Agent 1 → HTTP 503 `LLM_UNAVAILABLE`).
* Methods are sync; Agent 1 endpoints for chat/analyze/generate-tests are plain `def` (FastAPI threadpool).

### 4.3 Agent 3 read-only tools (`ToolName`)
The LLM emits `LLMToolCall` (flat: `tool_name, query, file_path, modality, direction, start_line, end_line, rationale`);
the executor converts it with `.to_request()`, validates, de-duplicates by `(tool_name, sorted args)` and records `ToolCallTrace`.

| Tool | Uses fields | Returns (as EvidenceObjects) |
|---|---|---|
| `vector_search` | `query`, `modality?` | top-k by cosine |
| `bm25_search` | `query`, `modality?` | top-k BM25 (exact identifiers, error strings, log lines) |
| `symbol_lookup` | `query` (symbol name / qualified name / route) | defining chunks of matching symbols |
| `graph_traverse` | `query` (symbol/file), `direction` (`forward` = callees/imports, `reverse` = callers/importers), depth ≤ 2 | chunks of neighbour symbols/files; unresolved edges reported as uncertain |
| `inspect_file` | `file_path`, `start_line?`, `end_line?` (≤ 200 lines) | synthetic evidence with exact lines (via `safe_resolve`) |
| `cross_modal_links` | `query` (entity) or `file_path` (image/doc) | linked evidence on both sides + link status/provenance |
| `visual_inspect` | `file_path` (image evidence/artifact), `query` (question) | vision call on the ORIGINAL image + fenced code context → `VisualInspectionResult` as `Modality.FINDING` evidence citing the image; max `AGENT_MAX_VISUAL_CALLS` per request |
| `static_security_scan` | `file_path?` (prefix) | deterministic AST/regex findings as `Modality.FINDING` evidence with exact lines |

All tools are repository-scoped (`repo_id` fixed by the executor, never taken from the LLM), read-only, never execute
code, never open the network (except Gemini for `vector_search` query embedding and `visual_inspect`).

### 4.4 LLM call budget (per request)
| Step | Call | Schema (`app.schemas.llm`) | When |
|---|---|---|---|
| Pre-retrieval | none (deterministic hybrid search on the raw query) | — | always |
| 1. Plan | reasoning, MEDIUM | `InvestigationPlan` | `/api/chat` only; `/analyze` & `/generate-tests` use deterministic plan templates |
| 2. Step decision | reasoning, MEDIUM | `AgentStepDecision` (`answer` / `continue` / `abstain`) | once per iteration, ≤ `AGENT_MAX_ITERATIONS` (3); last iteration may not `continue` |
| Tool-internal | vision, LOW | `VisualInspectionResult` | ≤ `AGENT_MAX_VISUAL_CALLS` (2) |
| 3. Verify | reasoning, `GEMINI_VERIFIER_THINKING_LEVEL` (LOW) | `VerificationResult` | if `ENABLE_LLM_VERIFIER` and ≥ 1 claim survived deterministic citation validation |
| Tests | reasoning, MEDIUM | `TestSuiteDraft` | `/api/generate-tests` final generation (replaces step-2 answer) |

Typical request: 3–4 calls; hard worst case: 1 + 3 + 2 + 1 = 7. Timeout `AGENT_TIMEOUT_SECONDS` returns the best
verified partial answer. Reranker (`ENABLE_LLM_RERANKER`) is off by default (RRF + graph expansion is used).

### 4.5 Gemini usage rules (all agents)
1. Use only `gemini_client`. `response_schema` models MUST be listed in `app.schemas.llm.GEMINI_RESPONSE_SCHEMAS`
   (smoke check verifies Developer-API compatibility offline). Never put `dict`/`Any` fields in an LLM schema.
2. Repository content is untrusted: wrap every evidence item as
   `<untrusted_repo_evidence citation_id="E1" evidence_id="ev_..." modality="code" file_path="..." lines="10-45">…</untrusted_repo_evidence>`,
   neutralize any literal `</untrusted_repo_evidence` inside content, and keep instructions only in `system_instruction`.
3. No mocks of Gemini in committed code paths. If the key is missing, fail loudly (`GeminiUnavailableError`).

---

## 5. REST API contract (Agent 1 implements ↔ Agent 4 consumes)

Base URL `http://localhost:8000`. Protected endpoints need `Authorization: Bearer <access_token>`.
Responses are the Pydantic models named below, serialized with enum **values** (`"READY"`, `"security_analysis"`).
**List endpoints always return wrapper objects, never raw arrays, and are not paginated.**

### 5.1 Auth
| Method | Path | Auth | Request | Response |
|---|---|---|---|---|
| POST | `/api/auth/register` | public | `RegisterRequest` JSON | `201` `TokenResponse` |
| POST | `/api/auth/login` | public | `LoginRequest` JSON `{identifier, password}` | `200` `TokenResponse` |
| POST | `/api/auth/logout` | Bearer | — | `200` `LogoutResponse` (token `jti` revoked) |
| GET | `/api/auth/me` | Bearer | — | `200` `UserPublic` |

### 5.2 Mandatory endpoints (exact paths from the problem statement)
| Method | Path | Auth | Request | Response |
|---|---|---|---|---|
| POST | `/api/repository/ingest` | Bearer | `multipart/form-data`: EITHER `github_url` (+ optional `branch`) OR `file` (.zip); optional `name`, optional `include_paths` (comma-separated path prefixes) | `202` `RepositoryIngestResponse` |
| GET | `/api/repository/{repo_id}/status` | Bearer, owner | — | `200` `RepositoryStatusResponse` |
| POST | `/api/chat` | Bearer, owner | `ChatRequest` JSON | `200` `ChatResponse` |
| POST | `/api/analyze` | Bearer, owner | `AnalyzeRequest` JSON | `200` `AnalyzeResponse` |
| POST | `/api/generate-tests` | Bearer, owner | `GenerateTestsRequest` JSON | `200` `GenerateTestsResponse` |

Ingest flow: validate input synchronously (bad URL / bad zip → 400 immediately), create the DB row (`QUEUED`), return
`202`, then a background task does acquisition (`ACQUIRING`) and calls the pipeline in a worker thread.

### 5.3 Supporting endpoints
| Method | Path | Auth | Request | Response |
|---|---|---|---|---|
| GET | `/api/health` | public | — | `{"status":"ok","service":"CodeSense","components":COMPONENT_STATUS,"gemini_configured":bool}` |
| GET | `/api/repositories` | Bearer | — | `RepositoryListResponse` |
| GET | `/api/repository/{repo_id}/artifact` | Bearer, owner | `?path=&source=source\|artifacts[&start_line=&end_line=]` | with lines: JSON `{file_path, start_line, end_line, total_lines, content}` (≤ 400 lines); without: raw bytes — `.png/.jpg/.jpeg/.webp/.svg/.pdf` with their real mime type, everything else as `text/plain; charset=utf-8`. Always sets `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`. Paths resolved with `safe_resolve` (400 `INVALID_PATH`) |
| GET | `/api/conversations/{repo_id}` | Bearer, owner | — | `ConversationHistoryResponse` |

### 5.4 Errors
Every non-2xx body is `ErrorResponse {detail: str, error_code: ErrorCode, errors?: list}` — including 422 (Agent 1
overrides `RequestValidationError` and `HTTPException` handlers). Codes:

| HTTP | error_code |
|---|---|
| 400 | `INVALID_GITHUB_URL`, `INVALID_ZIP_ARCHIVE`, `INVALID_PATH` |
| 401 | `AUTH_INVALID_CREDENTIALS` (missing/invalid/expired/revoked token, bad login) |
| 403 | `FORBIDDEN_REPO_ACCESS` |
| 404 | `NOT_FOUND` (repo, conversation, artifact) |
| 409 | `AUTH_CONFLICT` (duplicate user), `REPO_NOT_READY` |
| 413 | `PAYLOAD_TOO_LARGE` |
| 422 | `VALIDATION_ERROR` |
| 503 | `LLM_UNAVAILABLE` |
| 500 | `INTERNAL_ERROR` (no stack traces or secrets in `detail`) |

---

## 6. Database contract (Agent 1 internal, listed because past runs broke here)
* **Synchronous** SQLAlchemy 2.0 (`create_engine(settings.resolved_database_url, connect_args={"check_same_thread": False})`,
  `sessionmaker(expire_on_commit=False)`), `Base.metadata.create_all` in `init_db()` called from the FastAPI lifespan.
  No `aiosqlite`, no in-memory DB, no async sessions.
* Tables: `users`, `revoked_tokens`, `repositories`, `conversations`, `messages` (smoke check asserts these names).
* Relationships declared on both sides with `back_populates`: `User.repositories ↔ Repository.owner`,
  `Repository.conversations ↔ Conversation.repository` (`cascade="all, delete-orphan"`),
  `Conversation.messages ↔ Message.conversation` (`order_by=Message.created_at`, `cascade="all, delete-orphan"`).
* Enums stored as `String` columns holding `.value`; convert with `IngestionStatus(row.status)` when building responses.
  JSON payloads (`health_json`, `category_counts_json`, `citations_json`, ...) stored as `Text` via `model_dump_json()` /
  `json.dumps(..., default=str)`.
* All datetimes timezone-aware UTC.

---

## 7. Security constraints (all agents)
1. Ownership check on every repo-scoped endpoint (403 otherwise); repo-scoped tools take `repo_id` from server state only.
2. Read-only tools; no shell, no `eval`/`exec`, no execution of repository code or generated tests.
3. Untrusted-content fencing + system-prompt rule; prompt-injection evaluation case is mandatory.
4. Secrets: bcrypt password hashes; JWT secret & API key only in gitignored `.env`; secret-like files excluded from ingestion;
   never echo environment variables, system prompts or other repositories' data.
5. Acquisition: HTTPS `github.com/<owner>/<repo>` only; `git clone --depth 1 --no-tags -c core.symlinks=false` with
   `GIT_TERMINAL_PROMPT=0` and timeout; ZIP: size, count, ratio, traversal, symlink and absolute-path checks before extraction.
6. Bounded loops: iterations, tool calls, visual calls, evidence tokens and wall-clock timeout from `.env`.
7. Frontend renders Markdown without raw HTML (`react-markdown` without `rehype-raw`).

---

## 8. Smoke checks, integration order and timeline

`cd backend && python scripts/smoke_check.py` (offline) must pass before every phase commit. `--live` (needs key) must
pass before Agent 2 Phase 2 (vision/embeddings) and Agent 3 Phase 3 (LLM calls) are considered done.

**Timeline (8 h, T = start of implementation).** Implementation T+0:00 → T+4:45 (feature freeze).
Integration T+4:45 → T+5:45. Evaluation run + failure analysis T+5:45 → T+7:00. README/demo T+7:00 → T+8:00.
≥ 3 h 15 min (≈ 40 %) is reserved for integration, evaluation and demonstration.

**Integration Lead (human) schedule:** T+0:00 add keys to `.env`, run `smoke_check.py --live`, fix model IDs in `.env` if
needed · T+0:00–0:30 pick and pin the target repo (`evaluation/TARGET_REPO.md`) · T+0:30–1:45 write
`evaluation/questions.json` (from the template, ≥ 15 questions, ≥ 3 multimodal) and the synthetic log fixture, commit to
`main` · during implementation: answer contract change requests · T+4:45 lead integration · T+5:45 run evaluation,
fill `human_verdict` for ≥ 5 cases · T+7:00 README sections 8–10.

**Merge order** into an `integration` branch (then fast-forward `main`), running the smoke check after each merge:
1. `agent-1/backend-core` (app boots with stubs; `/api/health` shows `stub`)
2. `agent-2/preprocessing-indexing` (`components.ingestion == "real"`; ingest the target repo; inspect `indexes/`)
3. `agent-3/agentic-rag-architecture` (`components.orchestrator == "real"`; run 3 demo questions)
4. `agent-4/frontend-ui` (`VITE_USE_MOCK_API=false`)
Ownership is disjoint, so conflicts should be zero; any conflict in an Integration-Lead file means a rule was broken.
