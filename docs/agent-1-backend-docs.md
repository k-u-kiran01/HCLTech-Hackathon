# Agent 1 — Backend Core, Auth, Acquisition & API Gateway Documentation

> **Owner:** Agent 1 (`agent-1/backend-core`)  
> **Scope:** Partition 1 (Auth, Repository Acquisition, Manifest), Partition 4 Entry (Auth & Ownership), Partition 6 Persistence (SQLite), and all REST endpoints (`docs/SHARED_CONTRACTS.md` §5, §6, §7).

---

## 1. Architecture & Request Lifecycle

Agent 1 implements the FastAPI platform shell, authentication layer, hardened repository acquisition pipeline, synchronous SQLite persistence layer, and REST gateway. It never imports Agent 2 (`app.indexing`) or Agent 3 (`app.agent`) directly—both are resolved exclusively through `app.interfaces.load_ingestion_pipeline()` and `app.interfaces.load_orchestrator()`.

```mermaid
flowchart TD
    REQ["HTTP Request"] --> CORS["CORSMiddleware"]
    CORS --> AUTH["get_current_user (HTTPBearer + JWT + revoked_tokens)"]
    AUTH --> OWN["get_owned_repository (404 / 403)"]
    OWN --> READY["require_ready (409 unless READY / PARTIAL_READY)"]
    READY --> HANDLER["Sync def endpoint (FastAPI threadpool)"]
    HANDLER -->|"/api/repository/ingest"| BG["BackgroundTasks: ACQUIRING -> acquire() -> load_ingestion_pipeline().run()"]
    HANDLER -->|"/api/chat, /analyze, /generate-tests"| ORCH["load_orchestrator() -> persist messages"]
    HANDLER --> ERR["Centralized Exception Handlers -> ErrorResponse envelope"]
```

### Server Startup (`lifespan` in `backend/app/main.py`)
1. Calls `init_db()` to create all 5 SQLite tables if missing.
2. Marks any repository left in `QUEUED`, `ACQUIRING`, `PREPROCESSING`, or `INDEXING` from an interrupted server process as `FAILED` (`"Ingestion interrupted by server restart."`).
3. Logs a warning (without echoing the key) if `JWT_SECRET_KEY` is still a placeholder or shorter than 32 characters.
4. Calls `load_ingestion_pipeline()` and `load_orchestrator()` so `GET /api/health` immediately reports accurate `"real"` vs. `"stub"` component status.

### Unified Error Envelope (`backend/app/api/errors.py` & `backend/app/main.py`)
Every non-2xx HTTP response—including missing auth headers (401), Pydantic validation errors (422), path traversal (400), Gemini unavailability (503), and unexpected server exceptions (500)—returns:
```json
{
  "detail": "Human-readable error summary",
  "error_code": "MACHINE_READABLE_ERROR_CODE",
  "errors": []
}
```
Pydantic v2 `RequestValidationError` details are sanitized recursively (`sanitize_validation_errors`) so non-JSON-serializable values (e.g., `ValueError` instances in `ctx`) never cause secondary 500 errors. Stack traces are logged server-side and never exposed to clients.

---

## 2. Authentication & Session Revocation (`backend/app/auth/`)

| Aspect | Implementation |
|---|---|
| Password hashing | `bcrypt.hashpw` with per-user random salt (`backend/app/auth/security.py`). Passwords exceeding bcrypt's 72 UTF-8 byte ceiling are explicitly rejected with HTTP `422 VALIDATION_ERROR` rather than silently truncated. |
| Token format | HS256 JWT via `PyJWT` containing `sub` (`user_id`), `jti` (`uuid4().hex`), `iat`, and `exp` (`settings.jwt_expire_minutes`). |
| Login | `POST /api/auth/login` accepts either `username` or `email` in `identifier`. Unknown accounts and wrong passwords return the exact same HTTP `401` message (`"Invalid username/email or password."`) to prevent user enumeration. |
| Missing/invalid token | `HTTPBearer(auto_error=False)` ensures missing or malformed headers return HTTP `401 AUTH_INVALID_CREDENTIALS` in the standard `ErrorResponse` envelope. |
| Logout revocation | `POST /api/auth/logout` stores the token's `jti` and `expires_at` in `revoked_tokens`. Every protected endpoint checks `revoked_tokens` before loading the user. |

---

## 3. Repository Acquisition & Security Defenses (`backend/app/acquisition/`)

### 3.1 GitHub HTTPS Cloner (`github_cloner.py`)
- **Strict URL allowlist:** `^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(\.git)?/?$` (rejects SSH, `file://`, embedded credentials, query strings, fragments, non-GitHub hosts, and `.`/`..` owner/repo segments with HTTP `400 INVALID_GITHUB_URL`).
- **Branch validation:** Rejects branch names starting with `-` or containing `..` to prevent git CLI flag injection.
- **Hardened subprocess:** Runs `git -c core.symlinks=false -c credential.helper= clone --depth 1 --no-tags [--branch <branch>] <url> <dest>` with `shell=False`, `timeout=settings.git_clone_timeout_seconds`, and `GIT_TERMINAL_PROMPT=0` + `GCM_INTERACTIVE=never` so missing/private repositories fail immediately instead of hanging on a prompt.
- **Metadata & cleanup:** Records `HEAD` commit SHA and resolved branch via `git rev-parse`, then removes `.git/` (using a Windows read-only-safe removal handler).

### 3.2 Hardened ZIP Extractor (`zip_extractor.py`)
- **Streaming upload cap:** Streams uploaded bytes in 64 KB chunks; immediately aborts and deletes the temp file with HTTP `413 PAYLOAD_TOO_LARGE` if size exceeds `settings.max_zip_upload_mb`.
- **Pre-extraction inspection (`infolist()`):** Rejects corrupt/non-ZIP files (`BadZipFile`), empty archives, absolute paths (`/etc/...`), Windows drive letters (`C:...`), `..` traversal segments, symlink entries (`(external_attr >> 16) & 0o170000 == 0o120000`), archives with `> max_extracted_files` members, uncompressed totals `> max_extracted_size_mb`, and any member with compression ratio `> 100x` (`400 INVALID_ZIP_ARCHIVE`).
- **Member-by-member streaming extraction:** Never calls `extractall()`. Tracks live extracted bytes against `max_extracted_size_mb` and per-member ratio (defeating spoofed ZIP headers) and verifies `target.resolve().is_relative_to(dest.resolve())` on every entry.
- **Single top-level folder stripping:** Automatically unwraps single-root archives (e.g., GitHub's `repo-main/`).

### 3.3 Manifest Builder (`manifest.py`) & Cleanup (`service.py`)
- Walks `source/` with `os.walk(..., followlinks=False)` and skips any symlinks via `os.lstat`.
- Delegates directory pruning, secret exclusion, binary detection, and classification strictly to `app.core.file_types` (`is_skipped_dir`, `is_secret_file`, `looks_binary`, `classify_file`, `BINARY_OK`).
- Supports optional `include_paths` prefixes while always retaining root `README*`, `LICENSE*`/`COPYING*`, and `docs/`.
- Detects SPDX license identifiers (`MIT`, `Apache-2.0`, `GPL-2.0`, `GPL-3.0`, `AGPL-3.0`, `BSD-2-Clause`, `BSD-3-Clause`, `MPL-2.0`, `LGPL-*`, else `"Unknown (see LICENSE)"`).
- Writes `data/repos/{repo_id}/manifest.json` atomically with `write_json_atomic`.
- On any failure during `acquire()`, deletes the partial `data/repos/{repo_id}/` directory and removes the temporary ZIP file.

---

## 4. Database Schema (`backend/app/db/`)

Synchronous SQLAlchemy 2.0 + stdlib SQLite (`data/codesense.db`) with `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`, and `PRAGMA busy_timeout=5000`. All timestamps use a UTC-normalizing `UTCDateTime` column type. Enums are persisted as `.value` strings and JSON payloads as `Text`.

| Table | Primary Key | Key Columns & Relationships |
|---|---|---|
| `users` | `user_id` (`uuid4().hex`) | `username` (unique, indexed), `email` (unique, indexed), `password_hash`, `created_at`. Relationship: `User.repositories` ↔ `Repository.owner`. |
| `revoked_tokens` | `jti` | `expires_at`, `revoked_at`. Populated on `/api/auth/logout`. |
| `repositories` | `repo_id` (`uuid4().hex`) | `owner_user_id` (FK `users`), `name`, `input_type`, `source_url`, `branch`, `commit_sha`, `license_name`, `include_paths_json`, `status`, `total_files`, `category_counts_json`, `health_json`, `error_message`, `created_at`, `updated_at`. Relationship: `Repository.conversations` ↔ `Conversation.repository` (`cascade="all, delete-orphan"`). Sole source of truth for ingestion status. |
| `conversations` | `conversation_id` (`uuid4().hex`) | `repo_id` (FK `repositories`), `owner_user_id` (FK `users`), `title`, `created_at`, `updated_at`. Relationship: `Conversation.messages` ↔ `Message.conversation` (`order_by=Message.created_at`, `cascade="all, delete-orphan"`). |
| `messages` | `message_id` (`uuid4().hex`) | `conversation_id` (FK `conversations`), `role`, `content`, `status`, `investigation_type`, `citations_json`, `findings_json`, `tool_trace_json`, `budget_usage_json`, `limitations_json`, `created_at`. |

---

## 5. Endpoint `curl` Examples & Observed Responses

Base URL: `http://localhost:8000` (examples below show real observed responses captured with Agent 2 & Agent 3 stubs active prior to branch merge).

### 5.1 `GET /api/health`
```bash
curl -s http://localhost:8000/api/health
```
```json
{
  "status": "ok",
  "service": "CodeSense",
  "components": {
    "ingestion": "stub",
    "orchestrator": "stub"
  },
  "gemini_configured": false
}
```

### 5.2 `POST /api/auth/register`
```bash
curl -s -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"alice","email":"alice@example.com","password":"SecurePass123!"}'
```
Observed `201 Created`:
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in_seconds": 28800,
  "user": {
    "user_id": "87ca048dbc7c4b239b9855fff49f0dc7",
    "username": "alice_b485c86c",
    "email": "alice_b485c86c@example.com",
    "created_at": "2026-12-10T07:48:17.979681Z"
  }
}
```

### 5.3 `POST /api/auth/login`
```bash
curl -s -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"identifier":"alice@example.com","password":"SecurePass123!"}'
```
Observed `200 OK`: returns `TokenResponse` (same schema as `/register`).

### 5.4 `GET /api/auth/me`
```bash
curl -s http://localhost:8000/api/auth/me \
  -H "Authorization: Bearer $TOKEN"
```
Observed `200 OK`:
```json
{
  "user_id": "87ca048dbc7c4b239b9855fff49f0dc7",
  "username": "alice_b485c86c",
  "email": "alice_b485c86c@example.com",
  "created_at": "2026-12-10T07:48:17.979681Z"
}
```

### 5.5 `POST /api/auth/logout`
```bash
curl -s -X POST http://localhost:8000/api/auth/logout \
  -H "Authorization: Bearer $TOKEN"
```
Observed `200 OK`:
```json
{
  "message": "Logged out successfully"
}
```

### 5.6 `POST /api/repository/ingest`
ZIP upload:
```bash
curl -s -X POST http://localhost:8000/api/repository/ingest \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@demo-repo.zip" \
  -F "name=demo-repo"
```
GitHub HTTPS URL:
```bash
curl -s -X POST http://localhost:8000/api/repository/ingest \
  -H "Authorization: Bearer $TOKEN" \
  -F "github_url=https://github.com/octocat/Hello-World" \
  -F "branch=master"
```
Observed `202 Accepted`:
```json
{
  "repo_id": "edf7cb7dfdd24472bb3c3b1172d11f94",
  "name": "demo-repo",
  "status": "QUEUED",
  "input_type": "zip_upload",
  "source_url": null,
  "branch": null,
  "commit_sha": null,
  "license_name": null,
  "message": "Repository queued for ingestion."
}
```

### 5.7 `GET /api/repository/{repo_id}/status`
```bash
curl -s http://localhost:8000/api/repository/$REPO_ID/status \
  -H "Authorization: Bearer $TOKEN"
```
Observed `200 OK`:
```json
{
  "repo_id": "edf7cb7dfdd24472bb3c3b1172d11f94",
  "owner_user_id": "87ca048dbc7c4b239b9855fff49f0dc7",
  "name": "demo-repo",
  "status": "PARTIAL_READY",
  "input_type": "zip_upload",
  "source_url": null,
  "branch": null,
  "commit_sha": null,
  "license_name": "MIT",
  "created_at": "2026-12-10T07:48:18.504138Z",
  "updated_at": "2026-12-10T07:48:18.608237Z",
  "total_files": 4,
  "category_counts": {
    "documentation": 2,
    "image": 1,
    "source_code": 1
  },
  "health": {
    "status": "PARTIAL_READY",
    "parser_coverage_ratio": 0.0,
    "total_evidence_objects": 0,
    "total_symbols": 0,
    "total_graph_edges": 0,
    "total_cross_modal_links": 0,
    "modalities": {
      "code": false,
      "docs": false,
      "pdfs": false,
      "images": false,
      "logs_and_tests": false,
      "api_and_sql": false
    },
    "indexes": {
      "vector_index": false,
      "bm25_index": false,
      "code_graph": false,
      "cross_modal_links": false,
      "evidence_store": false
    },
    "limitations": [
      "StubIngestionPipeline active: agent-2 (preprocessing/indexing) not merged."
    ],
    "failed_files": [],
    "error_message": null
  },
  "error_message": null
}
```

### 5.8 `GET /api/repositories`
```bash
curl -s http://localhost:8000/api/repositories \
  -H "Authorization: Bearer $TOKEN"
```
Observed `200 OK`: returns `{"repositories": [ ...RepositoryStatusResponse... ]}`.

### 5.9 `GET /api/repository/{repo_id}/artifact`
Code line range (JSON, capped at 400 lines, sets `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`):
```bash
curl -s "http://localhost:8000/api/repository/$REPO_ID/artifact?path=src/auth.py&source=source&start_line=1&end_line=3" \
  -H "Authorization: Bearer $TOKEN"
```
Observed `200 OK`:
```json
{
  "file_path": "src/auth.py",
  "start_line": 1,
  "end_line": 3,
  "total_lines": 3,
  "content": "def login(user, password):\n    \"\"\"Verify user.\"\"\"\n    return bool(user and password)"
}
```
Raw image bytes (`Content-Type: image/png`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`):
```bash
curl -i "http://localhost:8000/api/repository/$REPO_ID/artifact?path=docs/arch.png&source=source" \
  -H "Authorization: Bearer $TOKEN"
```

### 5.10 `POST /api/chat`
```bash
curl -s -X POST http://localhost:8000/api/chat \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo_id":"'$REPO_ID'","query":"How does login work?"}'
```
Observed `200 OK` (with stub orchestrator):
```json
{
  "conversation_id": "1ebb3a9fb3bd487ea8f129545c01c062",
  "repo_id": "edf7cb7dfdd24472bb3c3b1172d11f94",
  "investigation_type": "code_understanding",
  "status": "ABSTAINED",
  "answer": "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged.",
  "clarification_question": null,
  "citations": [],
  "findings": [],
  "limitations": [
    "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged."
  ],
  "unsupported_claims_removed": [],
  "tool_trace": [],
  "budget_usage": {
    "iterations_used": 0,
    "tool_calls_used": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "thinking_tokens": 0,
    "latency_ms": 0.0
  },
  "created_at": "2026-12-10T07:48:18.647768Z"
}
```

### 5.11 `GET /api/conversations/{repo_id}`
```bash
curl -s http://localhost:8000/api/conversations/$REPO_ID \
  -H "Authorization: Bearer $TOKEN"
```
Observed `200 OK`: returns `ConversationHistoryResponse` with persisted `user` and `assistant` turns ordered chronologically.

### 5.12 `POST /api/analyze`
```bash
curl -s -X POST http://localhost:8000/api/analyze \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo_id":"'$REPO_ID'","analysis_type":"security_analysis","target":"src/auth.py"}'
```
Observed `200 OK`:
```json
{
  "repo_id": "edf7cb7dfdd24472bb3c3b1172d11f94",
  "analysis_type": "security_analysis",
  "status": "ABSTAINED",
  "summary": "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged.",
  "findings": [],
  "citations": [],
  "limitations": [
    "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged."
  ],
  "tool_trace": [],
  "budget_usage": {
    "iterations_used": 0,
    "tool_calls_used": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "thinking_tokens": 0,
    "latency_ms": 0.0
  },
  "created_at": "2026-12-10T07:48:18.675341Z"
}
```

### 5.13 `POST /api/generate-tests`
```bash
curl -s -X POST http://localhost:8000/api/generate-tests \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"repo_id":"'$REPO_ID'","target_path":"src/auth.py","symbol_name":"login"}'
```
Observed `200 OK` (always enforces `manual_review_required: true`, `auto_executed: false`):
```json
{
  "repo_id": "edf7cb7dfdd24472bb3c3b1172d11f94",
  "target_path": "src/auth.py",
  "symbol_name": "login",
  "testing_framework": "pytest",
  "status": "ABSTAINED",
  "target_behavior_explanation": "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged.",
  "suggested_test_file_path": "tests/test_suggested.py",
  "full_test_code": "# stub: no tests generated\n",
  "test_cases": [],
  "citations": [],
  "limitations": [
    "StubAgenticOrchestrator active: agent-3 (agentic RAG) not merged."
  ],
  "tool_trace": [],
  "budget_usage": {
    "iterations_used": 0,
    "tool_calls_used": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "thinking_tokens": 0,
    "latency_ms": 0.0
  },
  "manual_review_required": true,
  "auto_executed": false,
  "safety_notice": "Suggested unit tests are generated for manual review only and have NOT been executed automatically.",
  "created_at": "2026-12-10T07:48:18.679652Z"
}
```

---

## 6. Robustness Checks (Observed Results)

All checks below were executed directly against the real FastAPI application (`app.main:app`) and real SQLite database (`data/codesense.db`) on branch `agent-1/backend-core`.

| # | Scenario | Endpoint & Input | Observed HTTP Status | Observed `error_code` | Observed `detail` |
|---|---|---|---|---|---|
| 1 | Missing token | `POST /api/chat` without `Authorization` header | `401` | `AUTH_INVALID_CREDENTIALS` | `Authentication credentials were not provided.` |
| 2 | Revoked token | `GET /api/auth/me` after `POST /api/auth/logout` | `401` | `AUTH_INVALID_CREDENTIALS` | `Authentication token has been revoked.` |
| 3 | Cross-user access | User B calls `GET /api/repository/{repo_id}/status` for User A's repo | `403` | `FORBIDDEN_REPO_ACCESS` | `You do not have permission to access this repository.` |
| 4 | Invalid GitHub URL | `POST /api/repository/ingest` with `https://user:pass@github.com/octocat/Hello-World?token=1` | `400` | `INVALID_GITHUB_URL` | `Only public HTTPS GitHub URLs of the form https://github.com/<owner>/<repo> are allowed.` |
| 5 | Non-ZIP upload | `POST /api/repository/ingest` with plain text bytes uploaded as `not_a_zip.zip` | `400` | `INVALID_ZIP_ARCHIVE` | `Uploaded file is not a valid ZIP archive.` |
| 6 | Traversal ZIP (Zip-Slip) | `POST /api/repository/ingest` with ZIP containing `../../evil.txt` | `400` | `INVALID_ZIP_ARCHIVE` | `ZIP archive contains an unsafe path entry: '../../evil.txt'` |
| 7 | Oversized upload | `POST /api/repository/ingest` exceeding `max_zip_upload_mb` | `413` | `PAYLOAD_TOO_LARGE` | `Uploaded ZIP exceeds maximum size of 1 MB.` |
| 8 | Path-traversal artifact request | `GET /api/repository/{repo_id}/artifact?path=../../codesense.db&source=source` | `400` | `INVALID_PATH` | `Path traversal rejected: '../../codesense.db'` |
| 9 | Repo not ready | `POST /api/chat` while repo status is `INDEXING` | `409` | `REPO_NOT_READY` | `Repository '<id>' is not ready for queries (status: INDEXING).` |
| 10 | Request validation (422) | `POST /api/analyze` with `analysis_type: "test_generation"` | `422` | `VALIDATION_ERROR` | `Request validation failed` (+ JSON-safe `errors` list) |
| 11 | Missing Gemini API key | Route raising `GeminiUnavailableError` | `503` | `LLM_UNAVAILABLE` | `GEMINI_API_KEY is not configured.` |

Additionally verified offline:
- Symlink ZIP entry (`0o120777 << 16`) -> `400 INVALID_ZIP_ARCHIVE`
- Zip-bomb compression ratio (`> 100x`) -> `400 INVALID_ZIP_ARCHIVE`
- Duplicate registration (username or email) -> `409 AUTH_CONFLICT`
- Password > 72 UTF-8 bytes (`'é' * 40`) -> `422 VALIDATION_ERROR`
- Startup recovery: repo left in `INDEXING` automatically marked `FAILED` on server boot
- `python scripts/smoke_check.py`: **8/8 checks passed**

---

## 7. Known Limitations

1. **Single-process background ingestion:** FastAPI `BackgroundTasks` runs ingestion in the API process threadpool rather than an external distributed queue (e.g., Celery/Redis). Server restarts interrupt active ingestion jobs, which the startup lifespan hook detects and marks as `FAILED`.
2. **Revoked token pruning:** `revoked_tokens` persists `jti` entries indefinitely in SQLite; at hackathon scale this table stays tiny, though production deployments should periodically purge rows where `expires_at < now()`.
3. **Stub components until merge:** Until `agent-2/preprocessing-indexing` and `agent-3/agentic-rag-architecture` are merged, `/api/health` reports `{"ingestion": "stub", "orchestrator": "stub"}`, ingested repos finish in `PARTIAL_READY`, and RAG endpoints return schema-valid `ABSTAINED` responses.

---

## 8. Contract Change Requests (for Integration Lead)

- **Note on FastAPI >= 0.166 in `backend/scripts/smoke_check.py`:** In FastAPI `0.166.0` (installed by `fastapi>=0.115.0,<1.0.0`), `app.include_router(router)` appends a `fastapi.routing._IncludedRouter` wrapper to `app.routes` instead of flattening `APIRoute` objects directly. Consequently, `{(m, r.path) for r in app.routes for m in getattr(r, "methods", set())}` in `scripts/smoke_check.py` skips routes added via `include_router()`.  
  - **Current mitigation (Agent 1):** `backend/app/main.py` mounts router endpoints via the public `app.add_api_route(...)` API (`_mount_router`), so `scripts/smoke_check.py` passes **8/8** with zero changes to Integration-Lead files.
  - **Optional follow-up for Integration Lead:** Consider updating `scripts/smoke_check.py` to inspect `app.openapi()["paths"]` (or pin `fastapi`) if future branches call `app.include_router()`.
