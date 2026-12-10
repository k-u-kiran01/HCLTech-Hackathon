# Agent 1 Task Guide — Backend Core, Auth, Repository Acquisition & API Gateway

> **Role:** Backend platform & security engineer · **Branch:** `agent-1/backend-core`
> **Covers:** Partition 1 (auth, acquisition, manifest), Partition 4 entry (auth + ownership), Partition 6 persistence,
> all REST endpoints (problem statement §5, §9, §9.1).
> **Read first:** `docs/SHARED_CONTRACTS.md` (all of it), `backend/app/config.py`, `backend/app/interfaces.py`,
> `backend/app/core/storage.py`, `backend/app/schemas/{auth,repository,rag}.py`.

## 1. Rules
1. `git checkout main && git pull && git checkout -b agent-1/backend-core`. Python 3.12 venv in `backend/.venv`.
2. Create/edit ONLY: `backend/app/main.py`, `backend/app/db/`, `backend/app/auth/`, `backend/app/acquisition/`,
   `backend/app/api/`, `docs/agent-1-backend-docs.md`. Never edit Integration-Lead files (see contract §1) — file a
   "Contract change request" in your docs and notify the Integration Lead instead.
3. Get the pipeline/orchestrator ONLY through `app.interfaces.load_ingestion_pipeline()` / `load_orchestrator()`.
   Never import `app.indexing` or `app.agent` directly.
4. Test-light: no pytest suites. Before every commit: `python -m compileall -q app` and `python scripts/smoke_check.py`
   (from `backend/`), plus the manual checks listed per phase.
5. Commit + push after every phase with the given message. Settings only via `from app.config import settings`.

## 2. Phases

### Phase 1 — Sync database layer + FastAPI shell (≈45 min)
- `db/database.py`: `engine = create_engine(settings.resolved_database_url, connect_args={"check_same_thread": False})`,
  `SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)`, `Base(DeclarativeBase)`, `init_db()` (imports models,
  `create_all`), `get_db()` generator dependency yielding a `Session`. **No aiosqlite / async sessions.**
- `db/models.py` (table names are checked by the smoke test):
  - `users`: `user_id` (str PK, `uuid4().hex`), `username` (unique, index), `email` (unique, index), `password_hash`, `created_at`.
  - `revoked_tokens`: `jti` PK, `expires_at`, `revoked_at`.
  - `repositories`: `repo_id` PK, `owner_user_id` FK users, `name`, `input_type` (String = enum value), `source_url`,
    `branch`, `commit_sha`, `license_name`, `include_paths_json`, `status` (String = `IngestionStatus` value),
    `total_files`, `category_counts_json`, `health_json`, `error_message`, `created_at`, `updated_at`.
  - `conversations`: `conversation_id` PK, `repo_id` FK, `owner_user_id` FK, `title`, `created_at`, `updated_at`.
  - `messages`: `message_id` PK, `conversation_id` FK, `role`, `content`, `status`, `investigation_type`,
    `citations_json`, `findings_json`, `tool_trace_json`, `budget_usage_json`, `limitations_json`, `created_at`.
  - Relationships with `back_populates` on BOTH sides: `User.repositories/Repository.owner`,
    `Repository.conversations/Conversation.repository` (cascade delete-orphan),
    `Conversation.messages/Message.conversation` (`order_by=Message.created_at`, cascade delete-orphan).
  - All datetimes `DateTime(timezone=True)` with UTC values. JSON columns are `Text`.
- `db/crud.py`: small sync helpers; one function `repo_to_status_response(row) -> RepositoryStatusResponse` and
  `repo_to_context(row) -> RepoContext` that convert String columns back to enums (`IngestionStatus(row.status)`).
- `main.py`: `FastAPI(title="CodeSense API", version="1.0.0", lifespan=...)`; lifespan calls `init_db()` and marks repos
  left in `QUEUED/ACQUIRING/PREPROCESSING/INDEXING` as `FAILED` ("interrupted by server restart"). Log a warning if
  `settings.jwt_secret_is_placeholder`. CORS from `settings.cors_origin_list`.
- Exception handlers producing `ErrorResponse` for `HTTPException`, `RequestValidationError` (422, `detail="Request validation failed"`,
  `errors=exc.errors()` made JSON-safe), `GeminiUnavailableError` (503 `LLM_UNAVAILABLE`), `UnsafePathError` (400 `INVALID_PATH`),
  and a catch-all 500 `INTERNAL_ERROR` (log the traceback, never return it). Helper `api_error(status, code, detail)`.
- `GET /api/health` → `{"status":"ok","service":settings.app_name,"components":COMPONENT_STATUS,"gemini_configured":settings.gemini_configured}`
  (call both `load_*()` at startup so `components` is filled).
- Check: `uvicorn app.main:app --port 8000` from `backend/`; `/docs` loads; smoke check passes the DB check with real tables.
- Commit: `feat(agent-1): phase 1 - sync sqlite models, fastapi shell, error envelope`

### Phase 2 — Authentication (§9.1) (≈40 min)
- `auth/security.py`: bcrypt `hash_password`/`verify_password` (bcrypt limits input to 72 bytes: reject longer passwords
  with 422 rather than silently truncating); `create_access_token(user_id) -> (token, expires_in_seconds)` with `sub`,
  `jti` (uuid4 hex), `iat`, `exp`; `decode_access_token`; dependency `get_current_user` (HTTPBearer, `auto_error=False`
  so a missing header returns our 401 envelope, checks `revoked_tokens`, loads user).
- `auth/router.py`: register (`201`, 409 `AUTH_CONFLICT` on duplicates), login (`identifier` = username OR email; same
  401 message for unknown user and wrong password), logout (stores `jti` + `exp`), me.
- Check in `/docs`: register → me → logout → me returns 401 with the error envelope.
- Commit: `feat(agent-1): phase 2 - bcrypt auth, jwt sessions, logout revocation`

### Phase 3 — Secure acquisition + manifest (≈70 min)
- `acquisition/github_cloner.py`: accept only `^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?(\.git)?/?$`
  (no credentials, query strings, SSH, `file://`). Run
  `["git","-c","core.symlinks=false","-c","credential.helper=","clone","--depth","1","--no-tags", ("--branch", b)?, url, dest]`
  with `subprocess.run(shell=False, timeout=settings.git_clone_timeout_seconds, env={**os.environ, "GIT_TERMINAL_PROMPT":"0", "GCM_INTERACTIVE":"never"})`
  (prevents credential pop-ups hanging the worker for missing/private repos). Record `git rev-parse HEAD` and
  `--abbrev-ref HEAD`, then delete `.git/`. On failure → `FAILED` with a clear message.
- `acquisition/zip_extractor.py`: stream the upload to a temp file counting bytes (> `max_zip_upload_mb` → 413).
  Before extracting, inspect `infolist()`: reject absolute paths, drive letters, `..`, symlinks
  (`(external_attr >> 16) & 0o170000 == 0o120000`), > `max_extracted_files` members, total uncompressed >
  `max_extracted_size_mb`, any member with compression ratio > 100. Extract member-by-member with a running byte
  counter, verifying each target with `Path.resolve().is_relative_to(dest)`. Corrupt zip (`BadZipFile`) → 400
  `INVALID_ZIP_ARCHIVE`. If everything sits under one top-level folder, strip it.
- `acquisition/manifest.py`: walk `source/` with `os.walk(followlinks=False)`, skip symlinks (`os.lstat`).
  Use the shared `app.core.file_types` helpers — do not write your own lists:
  - prune dirs with `is_skipped_dir(name)`; skip `is_secret_file(rel_path)`; skip files > `max_file_size_mb`;
  - read the first 8 KB once: `classify_file(rel_path, head)` → `(FileCategory, language)`; skip `looks_binary(head)`
    unless the category is `IMAGE`/`PDF`; `UNSUPPORTED` files are counted (`filtered_out_count`) but not listed.
  - If `include_paths` given, keep only files under those prefixes (always keep root `README*`, `LICENSE*`, and `docs/`).
  - License: detect SPDX id from root `LICENSE*`/`COPYING*` (MIT, Apache-2.0, GPL-2.0/3.0, AGPL-3.0, BSD-2/3-Clause, MPL-2.0, LGPL), else `"Unknown (see LICENSE)"`.
  - `sha256`, POSIX `relative_path`; write `RepositoryManifest` with `write_json_atomic(settings.repo_manifest_path(repo_id), manifest.model_dump(mode="json"))`.
- `acquisition/service.py`: `acquire(repo_id, ...) -> RepositoryManifest`; removes the partial repo dir on failure.
- Check: acquire a small public repo and a crafted traversal zip (must be rejected); inspect `manifest.json`.
- Commit: `feat(agent-1): phase 3 - safe github clone, zip-slip/bomb defenses, manifest builder`

### Phase 4 — REST endpoints + background ingestion (≈80 min)
- `api/deps.py`: `get_owned_repository(repo_id, user, db)` → 404 `NOT_FOUND` / 403 `FORBIDDEN_REPO_ACCESS`;
  `require_ready(repo)` → 409 `REPO_NOT_READY` unless `READY`/`PARTIAL_READY`.
- `api/repositories.py`:
  - `POST /api/repository/ingest` (multipart: `github_url`, `branch`, `file`, `name`, `include_paths`). Exactly one of
    `github_url`/`file` (else 400). Validate URL / save+validate zip synchronously, create the row (`QUEUED`), return
    `202 RepositoryIngestResponse`, and schedule a **sync** background function via `BackgroundTasks`:
    `ACQUIRING` → `acquire()` → update metadata/category counts → `load_ingestion_pipeline().run(manifest, status_callback=cb)`
    → store final status + `health_json`. Wrap everything in try/except → `FAILED` + `error_message`.
  - `cb(repo_id, status, health, message)` opens `SessionLocal()`, updates the row (`status.value`, `health_json`, `updated_at`), commits, swallows/logs errors.
  - `GET /api/repository/{repo_id}/status` → `RepositoryStatusResponse` from the DB row (no status.json exists).
  - `GET /api/repositories` → `RepositoryListResponse` (wrapper object).
  - `GET /api/repository/{repo_id}/artifact` → exactly as contract §5.3, using `app.core.storage.safe_resolve`.
- `api/rag.py` (plain `def` endpoints so they run in the threadpool):
  - `POST /api/chat`: owner + ready checks; load or create the conversation (a supplied `conversation_id` must belong to
    this user and repo, else 404); history = last `settings.agent_history_turns` messages as `ConversationTurn`s;
    call `load_orchestrator().run_chat(request, conversation_id, history, repo_to_context(repo))`; persist the user and
    assistant messages (citations/findings/tool_trace/budget/limitations JSON); return the `ChatResponse`.
  - `POST /api/analyze`, `POST /api/generate-tests`: same checks; for tests assert `auto_executed is False` and
    `manual_review_required is True` before returning.
  - `GET /api/conversations/{repo_id}` → `ConversationHistoryResponse`.
- Check (Swagger): register two users → ingest → poll status → artifact (code lines + an image) → chat/analyze/tests
  (stub responses are fine until Agent 3 merges) → user B gets 403 on user A's repo → bad URL 400 → traversal zip 400.
- Commit: `feat(agent-1): phase 4 - rest api, background ingestion, ownership checks`

### Phase 5 — Documentation + robustness evidence (≈30 min)
- `docs/agent-1-backend-docs.md`: request lifecycle, auth/logout, acquisition defenses, DB schema, curl examples for
  every endpoint (request + real response), limitations, and a **"Robustness checks" table with the actual observed
  status codes** for: missing token, revoked token, cross-user access, invalid GitHub URL, non-zip upload, traversal zip,
  oversized upload, path-traversal artifact request, repo not ready. Agent 3 links this table from the evaluation report.
- Commit: `docs(agent-1): phase 5 - backend docs and robustness check results`

### Phase 6 — Integration support (from T+4:45)
Help the Integration Lead merge in contract §8 order; fix only Agent 1 files.

## 3. Ready-to-merge checklist
- [ ] Five mandatory endpoints at the exact paths; `/docs` shows request/response models for each.
- [ ] Every error body is `{detail: str, error_code, errors?}` (including 401 without a header and 422).
- [ ] Cross-user access → 403; repo not ready → 409; missing Gemini key → 503 `LLM_UNAVAILABLE`.
- [ ] No direct imports of `app.indexing` / `app.agent`; stubs come only from `app.interfaces` loaders.
- [ ] `python scripts/smoke_check.py` passes (DB tables, routes, 401 envelope).
