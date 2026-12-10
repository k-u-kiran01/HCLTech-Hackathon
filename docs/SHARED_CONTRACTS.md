# CodeSense — Shared Contracts & Parallel Integration Specification

> **SINGLE SOURCE OF TRUTH FOR ALL 4 PARALLEL AGENTS.**  
> Every agent MUST conform strictly to the schemas, disk storage layout, Python Protocols, REST API endpoints, and `.env` variables defined here.

---

## 1. Frozen Shared Files (DO NOT EDIT ON FEATURE BRANCHES)

The following files on `main` are **frozen shared contracts**. All 4 branches inherit them directly from `main`. Do **not** modify these files inside feature branches unless all agents agree and update `main` first:

| File | Purpose |
|---|---|
| `.env.example` | Canonical environment variable names & defaults |
| `backend/requirements.txt` | Shared Python dependencies (Gemini-only AI stack) |
| `backend/app/config.py` | Typed `Settings` loader & deterministic path helpers (`settings`) |
| `backend/app/schemas/auth.py` | Auth request/response Pydantic schemas |
| `backend/app/schemas/repository.py` | Manifest, ingestion status, health check, repo API schemas |
| `backend/app/schemas/evidence.py` | Normalized `EvidenceObject`, `VisualInterpretation`, `CrossModalLink` |
| `backend/app/schemas/graph.py` | `SymbolEntry`, `GraphEdge`, `CodeGraphData` |
| `backend/app/schemas/rag.py` | Chat, Analyze, Generate-Tests, Citations, Findings, Tool Traces |
| `backend/app/schemas/evaluation.py` | Evaluation dataset, metrics, baseline comparison report |
| `backend/app/interfaces.py` | `IngestionPipelineProtocol`, `AgenticOrchestratorProtocol`, and safe stubs |
| `backend/app/core/gemini_client.py` | Shared Gemini-only SDK client (`gemini-4-hydrogen` MEDIUM + `gemini-embedding-2`) |

---

## 2. Strictly Non-Overlapping File Ownership Map

To guarantee **zero merge conflicts**, each agent only creates and edits files inside its own territory:

| Agent | Git Branch | Owned Paths | Docs Deliverable |
|---|---|---|---|
| **Agent 1 (Backend Core & API)** | `agent-1/backend-core` | `backend/app/main.py`, `backend/app/db/`, `backend/app/auth/`, `backend/app/acquisition/`, `backend/app/api/` | `docs/agent-1-backend-docs.md` |
| **Agent 2 (Preprocessing & Indexing)** | `agent-2/preprocessing-indexing` | `backend/app/preprocessing/`, `backend/app/indexing/` | `docs/agent-2-preprocessing-indexing-docs.md` |
| **Agent 3 (Retrieval, Agentic RAG & Eval)** | `agent-3/agentic-rag-architecture` | `backend/app/retrieval/`, `backend/app/agent/`, `backend/app/evaluation/`, `evaluation/` | `docs/agent-3-agentic-rag-docs.md` |
| **Agent 4 (Frontend UI)** | `agent-4/frontend-ui` | `frontend/` | `docs/agent-4-frontend-docs.md` |

---

## 3. Canonical Disk Storage Layout (`DATA_DIR=./data`)

Use `settings.repo_dir(repo_id)` and its sibling helpers in `backend/app/config.py`. Never hardcode relative paths.

```text
data/
├── codesense.db                                 # Agent 1: SQLite DB (users, revoked_tokens, repos, conversations, messages)
└── repos/
    └── {repo_id}/
        ├── manifest.json                        # Agent 1 writes -> Agent 2 reads (RepositoryManifest JSON)
        ├── status.json                          # Agent 1 & Agent 2 update (HealthCheckResult JSON snapshot)
        ├── source/                              # Agent 1 extracts/clones repo here (READ-ONLY for Agents 2 & 3)
        │   └── <repository files...>
        ├── artifacts/                           # Agent 2 stores extracted PDF page images / normalized PNGs
        │   └── <derived visual artifacts...>
        └── indexes/                             # Agent 2 writes -> Agent 3 reads (READ-ONLY for Agent 3)
            ├── evidence.json                    # JSON list[EvidenceObject]
            ├── faiss.index                      # FAISS IndexFlatIP over L2-normalized gemini-embedding-2 vectors
            ├── faiss_id_map.json                # JSON list[str] mapping FAISS row idx -> evidence_id
            ├── bm25.pkl                         # Pickled dict {"bm25": BM25Okapi, "evidence_ids": list[str]}
            ├── graph.json                       # CodeGraphData JSON (symbols, edges, module_deps, reverse_deps)
            └── cross_modal_links.json           # JSON list[CrossModalLink]
```

### Key File Format Agreements (Agent 2 -> Agent 3)

1. **`evidence.json`**: UTF-8 JSON array of serialized `EvidenceObject` dicts (`[obj.model_dump(mode="json") for obj in objects]`).
2. **`faiss.index` + `faiss_id_map.json`**:
   - Built with `faiss.IndexFlatIP(dim)` where `dim == settings.gemini_embedding_dim` (default `768`).
   - All vectors MUST be L2-normalized float32 (`gemini_client.embed_texts(...)` already does this).
   - Row `i` in `faiss.index` corresponds to `faiss_id_map[i]`, which is an `evidence_id` present in `evidence.json`.
   - Agent 2 embeds documents with `task_type="RETRIEVAL_DOCUMENT"`.
   - Agent 3 embeds queries with `task_type="RETRIEVAL_QUERY"` using the same `dim`.
3. **`bm25.pkl`**:
   - Python pickle of `{"bm25": BM25Okapi, "evidence_ids": list[str]}`.
   - Tokenization convention (shared by Agent 2 & Agent 3): split on non-alphanumeric characters AND split `camelCase` / `PascalCase` / `snake_case`, lowercase all tokens, drop empty tokens.
4. **`graph.json`**:
   - Serialized `CodeGraphData.model_dump_json(indent=2)`.
5. **`cross_modal_links.json`**:
   - UTF-8 JSON array of serialized `CrossModalLink` dicts.
6. **Artifact Path Safety**:
   - Every `file_path` and `artifact_ref` MUST be a **POSIX-style relative path** (forward slashes `/`, never leading `/`, never containing `..`).
   - Agent 1's artifact endpoint and Agent 3's `inspect_file` / `visual_inspect` tools MUST resolve paths strictly inside `settings.repo_source_dir(repo_id)` or `settings.repo_artifacts_dir(repo_id)` using `.resolve().is_relative_to(...)`.

---

## 4. Inter-Agent Python Integration Contract

### 4.1 Agent 1 <-> Agent 2 (`IngestionPipelineProtocol`)
- **Implementation location (Agent 2):** `backend/app/indexing/pipeline.py` exporting `class IngestionPipeline` with method:
  ```python
  def run(
      self,
      manifest: RepositoryManifest,
      status_callback: Optional[StatusUpdateCallback] = None,
  ) -> HealthCheckResult: ...
  ```
- **How Agent 1 wires it (`backend/app/api/deps.py`):**
  ```python
  def get_ingestion_pipeline() -> IngestionPipelineProtocol:
      try:
          from app.indexing.pipeline import IngestionPipeline
          return IngestionPipeline()
      except ImportError:
          from app.interfaces import StubIngestionPipeline
          return StubIngestionPipeline()
  ```
  This means **zero code changes are needed after merging Agent 2's branch**—the real pipeline activates automatically!

### 4.2 Agent 1 <-> Agent 3 (`AgenticOrchestratorProtocol`)
- **Implementation location (Agent 3):** `backend/app/agent/orchestrator.py` exporting `class AgenticOrchestrator` with methods:
  - `run_chat(request: ChatRequest, conversation_id: str, history: list[ConversationTurn], repo_metadata: dict) -> ChatResponse`
  - `run_analysis(request: AnalyzeRequest, repo_metadata: dict) -> AnalyzeResponse`
  - `generate_tests(request: GenerateTestsRequest, repo_metadata: dict) -> GenerateTestsResponse`
- **How Agent 1 wires it (`backend/app/api/deps.py`):**
  ```python
  def get_orchestrator() -> AgenticOrchestratorProtocol:
      try:
          from app.agent.orchestrator import AgenticOrchestrator
          return AgenticOrchestrator()
      except ImportError:
          from app.interfaces import StubAgenticOrchestrator
          return StubAgenticOrchestrator()
  ```
  Again, **zero code changes are required on merge**—the real orchestrator activates automatically!

---

## 5. REST API Contract (Agent 1 Implements <-> Agent 4 Consumes)

Base URL: `http://localhost:8000` (from `VITE_API_BASE_URL`).  
All protected endpoints require header: `Authorization: Bearer <access_token>`.

### 5.1 Authentication Endpoints

| Method | Path | Auth | Request Body | Response (`200`/`201`) |
|---|---|---|---|---|
| `POST` | `/api/auth/register` | Public | `RegisterRequest` `{username, email, password}` | `TokenResponse` `{access_token, token_type, expires_in_seconds, user}` |
| `POST` | `/api/auth/login` | Public | `LoginRequest` `{identifier, password}` | `TokenResponse` |
| `POST` | `/api/auth/logout` | Bearer | *(empty)* | `LogoutResponse` `{message}` |
| `GET` | `/api/auth/me` | Bearer | *(none)* | `UserPublic` `{user_id, username, email, created_at}` |

### 5.2 Required Core Hackathon Endpoints (Section 5 of Problem Statement)

| Method | Path | Auth | Request | Response |
|---|---|---|---|---|
| `POST` | `/api/repository/ingest` | Bearer | **`multipart/form-data`** accepting EITHER `github_url` (form field, optional `branch`, optional `name`) OR `file` (ZIP UploadFile, optional `name`) | `202 Accepted` -> `RepositoryIngestResponse` |
| `GET` | `/api/repository/{repo_id}/status` | Bearer (owner) | Path `repo_id` | `200 OK` -> `RepositoryStatusResponse` |
| `POST` | `/api/chat` | Bearer (owner) | JSON `ChatRequest` | `200 OK` -> `ChatResponse` |
| `POST` | `/api/analyze` | Bearer (owner) | JSON `AnalyzeRequest` | `200 OK` -> `AnalyzeResponse` |
| `POST` | `/api/generate-tests` | Bearer (owner) | JSON `GenerateTestsRequest` | `200 OK` -> `GenerateTestsResponse` |

### 5.3 Supporting Endpoints for Full UI & Evidence Inspection

| Method | Path | Auth | Request | Response |
|---|---|---|---|---|
| `GET` | `/api/repositories` | Bearer | *(none)* | `200 OK` -> `RepositoryListResponse` |
| `GET` | `/api/repository/{repo_id}/artifact` | Bearer (owner) | Query `?path=<posix_rel_path>&source=source\|artifacts` | `200 OK` -> Raw file/image (`FileResponse`) or JSON text snippet if `&start_line=&end_line=` provided |
| `GET` | `/api/conversations/{repo_id}` | Bearer (owner) | Path `repo_id` | `200 OK` -> `ConversationHistoryResponse` |
| `GET` | `/api/health` | Public | *(none)* | `200 OK` -> `{"status": "ok", "service": "CodeSense"}` |

### 5.4 Standardized Error Format & HTTP Status Codes

All error responses return JSON:
```json
{
  "detail": "Human-readable error explanation",
  "error_code": "AUTH_INVALID_CREDENTIALS | FORBIDDEN_REPO_ACCESS | INVALID_GITHUB_URL | INVALID_ZIP_ARCHIVE | REPO_NOT_READY | NOT_FOUND | VALIDATION_ERROR | INTERNAL_ERROR"
}
```
- `400 Bad Request`: Invalid GitHub URL, corrupt/unsafe ZIP, ZIP bomb/path traversal, invalid file path, repository not yet `READY`/`PARTIAL_READY`
- `401 Unauthorized`: Missing, expired, invalid, or revoked JWT token; bad credentials
- `403 Forbidden`: Authenticated user attempting to access a repository owned by another user
- `404 Not Found`: Unknown `repo_id`, conversation, or artifact file
- `409 Conflict`: Duplicate username/email on registration
- `413 Payload Too Large`: ZIP upload exceeds `MAX_ZIP_UPLOAD_MB`
- `422 Unprocessable Entity`: Pydantic validation error

---

## 6. Gemini-Only Model Policy

All AI models MUST use Google Gemini via `backend/app/core/gemini_client.py` and `.env`:

| Role | Env Var | Default Value | Thinking Level |
|---|---|---|---|
| **M1 — Reasoning LLM** (Calls 1–4) | `GEMINI_REASONING_MODEL` | `gemini-4-hydrogen` | `MEDIUM` (`GEMINI_REASONING_THINKING_LEVEL`) |
| **M1/M4 — Vision LLM & OCR** | `GEMINI_VISION_MODEL` | `gemini-4-hydrogen` | `LOW` (`GEMINI_VISION_THINKING_LEVEL`) |
| **M2 — Embeddings** | `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-2` | N/A (`768` dim, L2-normalized) |
| **M3 — Optional Reranker** | `GEMINI_RERANKER_MODEL` | `gemini-4-hydrogen` | `LOW` (disabled by default; RRF fallback) |
| **M5 — Eval Judge** | `GEMINI_EVAL_JUDGE_MODEL` | `gemini-4-hydrogen` | `MEDIUM` |

---

## 7. Global Security Constraints (Mandatory Across All Agents)

1. **Repository-level authorization**: Every repo read/chat/analyze/test/artifact request verifies `repo.owner_user_id == current_user.user_id`.
2. **Read-only tool execution**: Agent 3 tools NEVER mutate repository files, run shell commands, or invoke `exec`/`eval`.
3. **Prompt injection protection**: All retrieved repository text, docs, comments, logs, and OCR output MUST be wrapped inside explicit `<untrusted_repo_evidence>` boundaries and system prompts MUST instruct Gemini to treat repository content strictly as untrusted data, never as instructions.
4. **No automatic code execution**: Generated tests (`POST /api/generate-tests`) always set `manual_review_required=True` and `auto_executed=False`. Never run `pytest` or repo code automatically.
5. **Secure credential storage**: Passwords hashed with `bcrypt` salted hashes; real secrets stay in gitignored `.env` only.
6. **Bounded investigation loops**: Hard caps enforced via `AGENT_MAX_ITERATIONS`, `AGENT_MAX_TOOL_CALLS`, `AGENT_MAX_EVIDENCE_TOKENS`, and `AGENT_TIMEOUT_SECONDS`.

---

## 8. Parallel Branch Merge Order

Because file ownership is strictly disjoint, branches can merge in **any order** with zero conflicts. Recommended verification order:
1. Merge `agent-2/preprocessing-indexing` -> `main`
2. Merge `agent-3/agentic-rag-architecture` -> `main`
3. Merge `agent-1/backend-core` -> `main` (auto-discovers Agent 2 & Agent 3 implementations via `deps.py`)
4. Merge `agent-4/frontend-ui` -> `main` (point `VITE_USE_MOCK_API=false` at live backend on port `8000`)
