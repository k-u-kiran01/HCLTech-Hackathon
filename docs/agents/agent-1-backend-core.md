# Agent 1 Task Guide — Backend Core, Auth, Repository Acquisition & API Gateway

> **Role:** Backend Platform & Security Engineer  
> **Git Branch:** `agent-1/backend-core`  
> **PlantUML Coverage:** Partition 1 (Authentication & Repository Acquisition), Partition 4 Entry (Auth & Repo Ownership Check), Partition 6 Persistence/Serving, and Section 5 Required REST APIs  
> **Prerequisites:** Read `docs/SHARED_CONTRACTS.md`, `backend/app/config.py`, `backend/app/interfaces.py`, and `backend/app/schemas/*` before writing any code.

---

## 1. Rules & Strict Boundaries

1. **Create your own branch from `main` immediately:**
   ```bash
   git checkout main
   git pull origin main
   git checkout -b agent-1/backend-core
   ```
2. **Allowed Paths (Create/Edit ONLY inside these):**
   - `backend/app/main.py`
   - `backend/app/db/` (`__init__.py`, `database.py`, `models.py`, `crud.py`)
   - `backend/app/auth/` (`__init__.py`, `security.py`, `router.py`)
   - `backend/app/acquisition/` (`__init__.py`, `github_cloner.py`, `zip_extractor.py`, `manifest.py`, `service.py`)
   - `backend/app/api/` (`__init__.py`, `deps.py`, `repositories.py`, `rag.py`)
   - `docs/agent-1-backend-docs.md`
3. **DO NOT MODIFY Frozen Shared Files:**
   - Do NOT edit `.env.example`, `backend/requirements.txt`, `backend/app/config.py`, `backend/app/interfaces.py`, `backend/app/core/gemini_client.py`, or `backend/app/schemas/*`.
   - Do NOT create files in `backend/app/preprocessing/`, `backend/app/indexing/`, `backend/app/retrieval/`, `backend/app/agent/`, `backend/app/evaluation/`, or `frontend/`.
4. **No Unit Tests Initially:** Do NOT create `tests/` or `pytest` files yet. Validate each phase via quick manual curl/Swagger smoke checks and `python -m py_compile`.
5. **Environment Variables:** Always import `settings` from `app.config`. Never hardcode secrets, paths, or limits.
6. **Commit & Push After Every Phase:** Follow the exact phase commits below so reviewers can inspect each milestone cleanly.

---

## 2. Phase-by-Phase Execution Plan

### Phase 1: Database Layer, FastAPI App Shell & Health Endpoint
**Goal:** Establish SQLite persistence (`SQLAlchemy` + `aiosqlite`), standard error handling, CORS, OpenAPI metadata, and `/api/health`.

**Files to Create:**
- `backend/app/db/__init__.py`
- `backend/app/db/database.py`
  - Async SQLAlchemy engine using `settings.resolved_database_url`.
  - Ensure `settings.resolved_data_dir` directory is created on startup (`mkdir(parents=True, exist_ok=True)`).
  - Export `AsyncSessionLocal`, `Base`, `init_db()`, and FastAPI dependency `get_db()`.
- `backend/app/db/models.py`
  - `User` (`user_id` UUID PK, `username` unique indexed, `email` unique indexed, `password_hash`, `created_at`)
  - `RevokedToken` (`jti` PK, `expires_at`, `revoked_at`) — enables true JWT logout invalidation
  - `Repository` (`repo_id` UUID PK, `owner_user_id` FK -> `users.user_id`, `name`, `input_type`, `source_url`, `branch`, `commit_sha`, `license_name`, `status`, `total_files`, `category_counts_json`, `health_json`, `error_message`, `created_at`, `updated_at`)
  - `Conversation` (`conversation_id` UUID PK, `repo_id` FK, `owner_user_id` FK, `title`, `created_at`, `updated_at`)
  - `Message` (`message_id` UUID PK, `conversation_id` FK, `role`, `content`, `status`, `citations_json`, `findings_json`, `tool_trace_json`, `budget_usage_json`, `created_at`)
- `backend/app/db/crud.py`
  - Clean async helper functions for creating/fetching users, revoking/checking JTIs, creating/updating repositories, and saving/fetching conversations & messages.
- `backend/app/main.py`
  - FastAPI app with title `CodeSense API`, version `1.0.0`, rich OpenAPI description, `lifespan` hook calling `await init_db()`.
  - `CORSMiddleware` configured from `settings.cors_origin_list`.
  - Custom exception handler returning standardized `{"detail": ..., "error_code": ...}` payloads (see `docs/SHARED_CONTRACTS.md` Section 5.4).
  - `GET /api/health` returning `{"status": "ok", "service": settings.app_name}`.

**Verification:** Boot `uvicorn app.main:app --port 8000` from `backend/` and verify `GET /api/health` and `/docs` load cleanly.

**Commit:**
```bash
git add backend/app/db backend/app/main.py
git commit -m "feat(agent-1): phase 1 - sqlite database models and fastapi app shell"
git push -u origin agent-1/backend-core
```

---

### Phase 2: Authentication & Session Security (Section 9.1)
**Goal:** Implement secure user registration, login, JWT access tokens with `jti` expiry, logout token revocation, and current-user dependency.

**Files to Create:**
- `backend/app/auth/__init__.py`
- `backend/app/auth/security.py`
  - `hash_password(plain: str) -> str` and `verify_password(plain: str, hashed: str) -> bool` using `bcrypt.hashpw` / `bcrypt.checkpw` with generated salt. NEVER store plaintext passwords.
  - `create_access_token(user_id: str, username: str) -> tuple[str, int]` using `PyJWT` (`HS256` from `settings.jwt_algorithm`, `settings.jwt_secret_key`, `settings.jwt_expire_minutes`, including `sub`, `jti`, `iat`, `exp`).
  - `decode_access_token(token: str) -> dict` validating signature and expiry.
  - `get_current_user` FastAPI dependency extracting `HTTPBearer` token, checking `RevokedToken` table by `jti`, loading `User` from DB, raising `401 Unauthorized` (`AUTH_INVALID_CREDENTIALS`) on any failure.
- `backend/app/auth/router.py`
  - `POST /api/auth/register` -> validates `RegisterRequest`, rejects duplicate username/email with `409 Conflict`, hashes password, inserts user, returns `TokenResponse` (`201 Created`).
  - `POST /api/auth/login` -> validates `LoginRequest` (`identifier` matches username OR email), verifies bcrypt hash, returns `TokenResponse`.
  - `POST /api/auth/logout` -> extracts token `jti` and `exp`, persists to `RevokedToken`, returns `LogoutResponse`.
  - `GET /api/auth/me` -> returns `UserPublic`.
- Wire `auth_router` into `backend/app/main.py`.

**Verification:** Use `/docs` to register a user, call `/api/auth/me`, logout, and confirm the revoked token receives `401`.

**Commit:**
```bash
git add backend/app/auth backend/app/main.py
git commit -m "feat(agent-1): phase 2 - bcrypt authentication, jwt sessions, and logout revocation"
git push origin agent-1/backend-core
```

---

### Phase 3: Secure Repository Acquisition & Manifest Builder (Partition 1)
**Goal:** Safely clone public GitHub HTTPS repositories or extract uploaded ZIP archives, detect license & commit metadata, filter irrelevant/secret files, classify remaining files, and emit `manifest.json`.

**Files to Create:**
- `backend/app/acquisition/__init__.py`
- `backend/app/acquisition/github_cloner.py`
  - Strictly validate URL: must be `https://github.com/<owner>/<repo>` (reject SSH URLs, `file://`, local paths, private tokens embedded in URL, shell metacharacters).
  - Run `git clone --depth 1` (with `--branch <branch>` if supplied) via `subprocess.run(..., shell=False, timeout=settings.git_clone_timeout_seconds)` into `settings.repo_source_dir(repo_id)`.
  - Read resolved branch (`git rev-parse --abbrev-ref HEAD`) and commit SHA (`git rev-parse HEAD`).
  - Remove `.git/` metadata directory after recording commit/branch (or exclude it during manifest creation).
- `backend/app/acquisition/zip_extractor.py`
  - Validate file extension `.zip` and upload size `<= settings.max_zip_upload_mb`.
  - Inspect `zipfile.ZipFile.infolist()` BEFORE extracting:
    - Reject total file count `> settings.max_extracted_files`.
    - Reject total uncompressed size `> settings.max_extracted_size_mb * 1024 * 1024` (ZIP bomb defense).
    - Reject any member with absolute path, drive letter, symlink (`(info.external_attr >> 16) & 0o170000 == 0o120000`), or `..` traversal; verify resolved target `.is_relative_to(dest_dir)` (Zip-Slip defense).
    - Stream-extract with running byte counter to catch spoofed zip headers.
  - If archive wraps everything inside a single top-level folder, normalize cleanly or keep consistent relative paths.
- `backend/app/acquisition/manifest.py`
  - Detect repository license by scanning root `LICENSE`, `LICENSE.md`, `LICENSE.txt`, `COPYING` (match common SPDX identifiers: MIT, Apache-2.0, GPL-3.0, BSD-3-Clause, MPL-2.0, etc., else `"Unknown / See LICENSE"`).
  - Skip irrelevant directories: `.git`, `node_modules`, `.venv`, `venv`, `env`, `__pycache__`, `dist`, `build`, `.next`, `.nuxt`, `target`, `vendor`, `.idea`, `.vscode`, `coverage`, `.pytest_cache`.
  - Skip secret/sensitive files (Security Guardrail): `.env`, `.env.*` (EXCEPT `.env.example`), `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `credentials.json`, `secrets.yaml`, `*.sqlite`, `*.db`, binaries larger than `settings.max_file_size_mb`.
  - Classify files into `FileCategory` (`app.schemas.repository.FileCategory`):
    - `SOURCE_CODE`: `.py`, `.js`, `.jsx`, `.ts`, `.tsx`, `.java`, `.go`, `.cpp`, `.cc`, `.c`, `.h`, `.hpp`, `.cs`, `.php`, `.rb`, `.rs`
    - `DOCUMENTATION`: `.md`, `.rst`, `.txt`, `.toml`, `.ini`, `.cfg`, `.env.example` (plus non-OpenAPI `.yaml`/`.yml`/`.json`)
    - `PDF`: `.pdf`
    - `IMAGE`: `.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`
    - `API_SPEC`: `.json`/`.yaml`/`.yml` whose filename matches `openapi|swagger` OR whose first 2 KB contains `"openapi"` or `"swagger"`
    - `SQL_SCHEMA`: `.sql`
    - `LOG`: `.log` or files inside `logs/` ending in `.txt`/`.json`
    - `TEST_REPORT`: `.xml`/`.html`/`.json` inside test-report dirs or matching `junit|pytest|test-report|coverage|surefire`
    - `UNSUPPORTED`: everything else (tracked in count, skipped safely)
  - Compute `sha256` and POSIX-normalized `relative_path` for each included `FileManifestEntry`.
  - Persist `RepositoryManifest` JSON to `settings.repo_manifest_path(repo_id)`.
- `backend/app/acquisition/service.py`
  - Coordinates acquisition -> manifest creation -> returns `(RepositoryManifest, metadata)`. Cleans up partial directory on failure.

**Verification:** Test acquisition via Python one-liner or Swagger on a small public GitHub repo and a test ZIP archive; inspect `data/repos/{repo_id}/manifest.json`.

**Commit:**
```bash
git add backend/app/acquisition
git commit -m "feat(agent-1): phase 3 - safe github cloning, zip-bomb/traversal extraction, and manifest builder"
git push origin agent-1/backend-core
```

---

### Phase 4: REST API Endpoints, Background Ingestion & Integration Wiring (Sections 5 & 9)
**Goal:** Implement ALL required hackathon endpoints and supporting UI endpoints using `IngestionPipelineProtocol` and `AgenticOrchestratorProtocol` auto-discovery.

**Files to Create:**
- `backend/app/api/__init__.py`
- `backend/app/api/deps.py`
  - `get_ingestion_pipeline() -> IngestionPipelineProtocol`: tries `from app.indexing.pipeline import IngestionPipeline`, falls back to `StubIngestionPipeline`.
  - `get_orchestrator() -> AgenticOrchestratorProtocol`: tries `from app.agent.orchestrator import AgenticOrchestrator`, falls back to `StubAgenticOrchestrator`.
  - `get_owned_repository(repo_id: str, current_user: User, db: AsyncSession) -> Repository`: returns `404` if repo doesn't exist, **`403 Forbidden`** (`FORBIDDEN_REPO_ACCESS`) if `repo.owner_user_id != current_user.user_id`.
- `backend/app/api/repositories.py`
  - `POST /api/repository/ingest` (Bearer, `multipart/form-data` with optional `github_url: str`, optional `branch: str`, optional `name: str`, optional `file: UploadFile`):
    - Reject if neither or both `github_url` and `file` are provided (`400`).
    - Run acquisition synchronously (or validate immediately, create DB row with status `QUEUED` -> `ACQUIRING` -> `PREPROCESSING`, persist `manifest.json`), then schedule `IngestionPipeline.run(manifest, status_callback=...)` via FastAPI `BackgroundTasks` (running sync pipeline inside threadpool with a thread-safe status update callback that updates both `status.json` and SQLite!).
    - Return `202 Accepted` with `RepositoryIngestResponse`.
  - `GET /api/repository/{repo_id}/status` (Bearer + ownership check):
    - Merges latest `status.json` (if written by Agent 2) with DB record and returns `RepositoryStatusResponse`.
  - `GET /api/repositories` (Bearer): returns `RepositoryListResponse` for `current_user`.
  - `GET /api/repository/{repo_id}/artifact` (Bearer + ownership check):
    - Query params: `path: str`, `source: Literal["source", "artifacts"] = "source"`, optional `start_line: int`, optional `end_line: int`.
    - Strictly enforce path containment inside `repo_source_dir` or `repo_artifacts_dir` (reject `..` or escaped paths with `400`).
    - If `start_line` is provided on a text file, return JSON `{"file_path": path, "start_line": ..., "end_line": ..., "total_lines": ..., "content": ...}`.
    - Otherwise return `FileResponse` (so Frontend can directly render PNG/JPG/SVG/PDF original artifacts!).
- `backend/app/api/rag.py`
  - Enforce repository ownership AND check `repo.status in (READY, PARTIAL_READY)` (return `400 REPO_NOT_READY` otherwise).
  - `POST /api/chat` -> loads/creates `Conversation`, fetches recent `ConversationTurn` history, invokes `orchestrator.run_chat(...)` in worker thread (`asyncio.to_thread`), saves user & assistant `Message` rows (with `citations`, `findings`, `tool_trace`, `budget_usage`), returns `ChatResponse`.
  - `POST /api/analyze` -> invokes `orchestrator.run_analysis(...)` in worker thread, returns `AnalyzeResponse`.
  - `POST /api/generate-tests` -> invokes `orchestrator.generate_tests(...)` in worker thread, asserts `response.auto_executed is False` and `response.manual_review_required is True`, returns `GenerateTestsResponse`.
  - `GET /api/conversations/{repo_id}` -> returns `ConversationHistoryResponse` for the user's repository.
- Wire `repositories_router` and `rag_router` into `backend/app/main.py`.

**Verification:** Start backend, test every endpoint in Swagger (`/docs`): register -> login -> ingest a repo -> poll `/status` -> call `/artifact` -> call `/chat`, `/analyze`, `/generate-tests` (confirming stubs respond cleanly until Agents 2 & 3 merge) -> test cross-user `403 Forbidden`.

**Commit:**
```bash
git add backend/app/api backend/app/main.py
git commit -m "feat(agent-1): phase 4 - rest api gateway, repo ownership checks, and auto-wired protocols"
git push origin agent-1/backend-core
```

---

### Phase 5: User-Readable Backend Documentation
**Goal:** Write clear, human-readable documentation explaining backend architecture, auth, security controls, database tables, and API usage examples.

**File to Create:**
- `docs/agent-1-backend-docs.md` covering:
  - Architecture & request lifecycle
  - Authentication & session revocation flow
  - Repository acquisition security defenses (GitHub URL allowlisting, Zip-Slip, ZIP-bomb, secret exclusion)
  - Database schema overview
  - Example `curl` / PowerShell requests & responses for all endpoints
  - Known limitations & assumptions

**Commit:**
```bash
git add docs/agent-1-backend-docs.md
git commit -m "docs(agent-1): phase 5 - add user-readable backend and api documentation"
git push origin agent-1/backend-core
```

---

## 3. Integration Readiness Checklist
Before signaling ready to merge into `main`:
- [ ] All 5 required hackathon endpoints (`/api/repository/ingest`, `/api/repository/{repo_id}/status`, `/api/chat`, `/api/analyze`, `/api/generate-tests`) match `docs/SHARED_CONTRACTS.md` verbatim.
- [ ] `deps.py` automatically imports `app.indexing.pipeline.IngestionPipeline` and `app.agent.orchestrator.AgenticOrchestrator` without requiring post-merge edits.
- [ ] Cross-user access to any repo endpoint returns `403 Forbidden`.
- [ ] Zero edits to frozen shared contract files or other agents' directories.
- [ ] `python -m py_compile` passes across all files in `backend/app/`.
