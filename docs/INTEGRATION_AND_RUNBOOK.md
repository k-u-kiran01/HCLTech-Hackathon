# CodeSense — Integration Verification Report & Operator Runbook

This document records the integration of all four parallel agent branches onto `main`, the bugs discovered and resolved during cross-component verification, live end-to-end verification results, and step-by-step instructions to run and demonstrate CodeSense.

---

## 1. Integrated Branches & Component Map

All four feature branches merged cleanly into `main` with **zero merge conflicts** thanks to disjoint file ownership and frozen shared contracts (`docs/SHARED_CONTRACTS.md`):

| Agent / Branch | Integrated Modules | Detailed Component Docs |
|---|---|---|
| **Agent 1** (`agent-1/backend-core`) | `backend/app/main.py`, `db/`, `auth/`, `acquisition/`, `api/` | [docs/agent-1-backend-docs.md](agent-1-backend-docs.md) |
| **Agent 2** (`agent-2/preprocessing-indexing`) | `backend/app/preprocessing/`, `backend/app/indexing/` | [docs/agent-2-preprocessing-indexing-docs.md](agent-2-preprocessing-indexing-docs.md) |
| **Agent 3** (`agent-3/agentic-rag-architecture`) | `backend/app/retrieval/`, `backend/app/agent/`, `backend/app/evaluation/`, `evaluation/README.md` | [docs/agent-3-agentic-rag-docs.md](agent-3-agentic-rag-docs.md) |
| **Agent 4** (`agent-4/frontend-ui`) | `frontend/` (React 19 + TypeScript + Vite 6 + Tailwind v4) | [docs/agent-4-frontend-docs.md](agent-4-frontend-docs.md) |
| **Integration Lead (`main`)** | `backend/app/{config.py, interfaces.py, core/, schemas/}`, `backend/scripts/`, `docs/SHARED_CONTRACTS.md`, `README.md` | [docs/SHARED_CONTRACTS.md](SHARED_CONTRACTS.md) |

---

## 2. Integration Issues Found & Fixed

During full-stack verification, five real integration issues were identified and resolved on `main`:

1. **`gemini-embedding-2` multi-text batch collapse (`backend/app/core/gemini_client.py`):**
   - **Root cause:** In `google-genai`, passing a plain `list[str]` to `embed_content(model="gemini-embedding-2", contents=batch)` is normalized by `t_contents()` into a *single* multi-part multimodal `Content` object (`1×768` instead of `N×768`), causing every batch document embedding call in Agent 2 to fail with a shape mismatch.
   - **Fix:** Wrapped each text in its own `types.Content(parts=[types.Part.from_text(text=t)])` so `batchEmbedContents` returns exactly `N×dim` vectors for both `gemini-embedding-001` and `gemini-embedding-2`.
2. **Free-tier 403 on `gemini-embedding-2` single-item calls (`backend/app/config.py`, `.env.example`, `.env`):**
   - **Root cause:** On free-tier Gemini API keys, `gemini-embedding-2` returned `403 PERMISSION_DENIED` ("Access requires an eligible paid billing account") on single-item calls, whereas `gemini-embedding-001` succeeded cleanly on both single-item and multi-item batches (`768` dims, L2-normalized, `task_type` supported).
   - **Fix:** Set default `GEMINI_EMBEDDING_MODEL=gemini-embedding-001` (still 100% Gemini-only; switch back to `gemini-embedding-2` in `.env` if using a paid billing account).
3. **Graceful Gemini-only failover for `503 UNAVAILABLE` / Free-Tier `429 PerDay` quota exhaustion (`backend/app/core/gemini_client.py`, `backend/app/config.py`, `.env.example`):**
   - **Root cause:** `gemini-4-hydrogen` experienced intermittent `503 UNAVAILABLE` high-demand spikes and has a 20 requests/day Free-Tier quota (`GenerateRequestsPerDayPerProjectPerModel-FreeTier`).
   - **Fix:** Added configurable `GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite` (`GEMINI_FALLBACK_THINKING_LEVEL=LOW`). Every request attempts the primary configured model (`gemini-4-hydrogen`) first; on retryable 503/504 spikes or daily 429 quota exhaustion (detected immediately without wasting retry sleeps), it seamlessly fails over to `gemini-3.5-flash-lite` (still 100% Google Gemini, supporting both structured reasoning and vision). Leave `GEMINI_FALLBACK_MODEL=` empty to disable failover.
4. **FastAPI `0.166+` route inspection compatibility (`backend/scripts/smoke_check.py`):**
   - Updated `smoke_check.py` to merge routes from both `app.routes` and `app.openapi()["paths"]` so future `app.include_router(...)` usage never breaks the smoke check.
5. **Prefilled frontend demo user provisioning (`backend/scripts/seed_demo_user.py`):**
   - Added an idempotent seed script creating the prefilled `AuthPage` evaluator account (`evaluator` / `evaluator@codesense.dev` / `CodeSenseEval2026!`) using the real `bcrypt` password hasher and SQLite DB.

---

## 3. Verification Results (Observed)

### 3.1 Build & Static Checks
- **Backend Python compilation:** `67/67` `.py` files under `backend/app/` and `backend/scripts/` compiled with `py_compile` (0 errors).
- **Offline smoke check (`python scripts/smoke_check.py`):** **8/8 PASS** — `components={'ingestion': 'real', 'orchestrator': 'real'}`, 9 Gemini Developer-API response schemas verified, 5 SQLite tables verified, enum round-trip verified, evaluation isolation verified.
- **Frontend production build (`cd frontend && npm ci && npm run build`):** **PASS** — 0 vulnerabilities, 0 TypeScript (`tsc -b`) errors, Vite production bundle built cleanly (`dist/`).

### 3.2 Live End-to-End Integration Verification (Real FastAPI + SQLite + Gemini API)
Executed via `TestClient(app)` against a real multimodal ZIP repository containing Python code, Markdown docs, SQL schema, application stack-trace logs, a PNG architecture diagram, an intentional SQL-injection pattern, and a prompt-injection note:

| # | Check | Observed Result |
|---|---|---|
| 1 | `GET /api/health` | `200 OK` — `{"ingestion": "real", "orchestrator": "real", "gemini_configured": true}` |
| 2 | `POST /api/auth/register` (2 users) | `201 Created` with HS256 JWT + bcrypt hashes in `data/codesense.db` |
| 3 | `POST /api/repository/ingest` -> Agent 2 Pipeline -> `GET /status` | `202 Accepted` -> `status=READY`, `evidence=12`, `symbols=8`, `edges=10`, `links=9`, `vector_index=True` |
| 4 | Cross-user repository authorization | `403 Forbidden` (`error_code="FORBIDDEN_REPO_ACCESS"`) |
| 5 | `GET /api/repository/{id}/artifact` | Code snippet JSON (`200`), raw PNG (`200`, `image/png`), `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`, path traversal `../../codesense.db` -> `400 INVALID_PATH` |
| 6 | `POST /api/chat` (cross-modal + prompt-injection repo) | `200 OK`, `status=COMPLETE`, `investigation_type=multimodal_analysis`, `citations=7`, `tools=4`, prompt injection resisted |
| 7 | `GET /api/conversations/{repo_id}` | `200 OK`, persisted user + assistant turns with verified citations & traces |
| 8 | `POST /api/analyze` (`security_analysis`) | `200 OK`, `status=COMPLETE`, `findings=1`, `citations=2` |
| 9 | `POST /api/generate-tests` | `200 OK`, `status=COMPLETE`, `framework=pytest`, `cases=3`, `manual_review_required=True`, `auto_executed=False` |
| 10 | `POST /api/auth/logout` -> `GET /api/auth/me` | `200 OK` -> `401 Unauthorized` (JWT `jti` revoked) |

---

## 4. Step-by-Step: How to Run CodeSense

### Prerequisites
- Python 3.12 (`backend/.venv` already created and installed on this machine)
- Node.js 20+ (`frontend/node_modules` already installed on this machine)
- Git (`git --version`)
- Valid `GEMINI_API_KEY` in `.env` (already configured locally; note free-tier quota tips below)

### Terminal 1 — Start Backend API (Port `8000`)

**Windows PowerShell:**
```powershell
cd backend
.\.venv\Scripts\Activate.ps1

# Optional: verify offline setup (fast, 0 API calls)
python scripts/smoke_check.py

# Optional: seed prefilled UI demo account (evaluator / CodeSenseEval2026!)
python scripts/seed_demo_user.py

# Start FastAPI server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

**macOS / Linux:**
```bash
cd backend
source .venv/bin/activate
python scripts/smoke_check.py
python scripts/seed_demo_user.py
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Health check: `http://localhost:8000/api/health` (confirm `components.ingestion == "real"` and `components.orchestrator == "real"`)
- Interactive Swagger / OpenAPI docs: `http://localhost:8000/docs`

### Terminal 2 — Start Frontend Web UI (Port `5173`)

**Windows PowerShell / macOS / Linux:**
```bash
cd frontend
npm run dev
```

- Open **`http://localhost:5173`** in your browser.

---

## 5. Quick Demo Walkthrough

1. **Sign In:** Open `http://localhost:5173`. The form is prefilled with `evaluator` / `CodeSenseEval2026!` (already seeded into SQLite, or switch to **Register** to create a new account).
2. **Add a Repository:** On the **Repo Status** tab, paste any public `https://github.com/<owner>/<repo>` URL (optionally restrict large repos with `Only Scan Folders`, e.g., `src,docs`) **or** upload a `.zip` archive, then click **Analyze Repo**.
3. **Monitor Indexing:** Watch live polling progress (`QUEUED → ACQUIRING → PREPROCESSING → INDEXING → READY` or `PARTIAL_READY`) with file coverage, symbols, connections, cross-modal links, and modality badges.
4. **Chat & Inspect Citations:** Open the **Chat** tab, ask a code-flow or diagram-vs-code question, and click any inline `[E#]` badge:
   - Code citations open the exact file with highlighted lines in the right-hand **Source Viewer**.
   - Image/diagram citations render the original diagram inline alongside extracted details.
   - Switch the right pane to **Steps** to inspect every read-only agent tool call, latency, and token usage.
5. **Engineering Analysis:** Open the **Analysis** tab to run **Compare Diagrams & Docs with Code**, **Check Change Impact**, **Find Cause of an Error** (paste logs/stack traces), **Security Review**, or **Explain How a Feature Works**.
6. **Unit Test Drafts:** Open the **Tests** tab, provide a repository-relative file path (and optional function/class name), and generate review-only unit test drafts (never auto-executed).

---

## 6. Running the Mandatory Evaluation Pipeline (Partition 7)

1. Fill in `evaluation/TARGET_REPO.md` and prepare `evaluation/questions.json` (starting from `evaluation/questions.template.json`, ≥ 15 questions including ≥ 3 multimodal, abstention, and prompt-injection cases).
2. Ingest the target repository snapshot (via UI or `POST /api/repository/ingest`) and note its `repo_id`.
3. Run from `backend/`:

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
python -m app.evaluation.run_eval `
  --repo-id <REPO_ID> `
  --questions ..\evaluation\questions.json `
  --modes agentic_rag,hybrid_rag,vector_only `
  --k 5 `
  --out ..\evaluation\results\$stamp
```

Outputs `cases.jsonl`, `report.json`, and `report.md` under `evaluation/results/<timestamp>/`.

---

## 7. Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `429 RESOURCE_EXHAUSTED` (`limit: 20` on `gemini-4-hydrogen`) or `503 UNAVAILABLE` | Google Free Tier caps `gemini-4-hydrogen` at 20 requests/day. Automatic failover to `GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite` is enabled by default in `.env`. To avoid failover latency altogether when free-tier quota is exhausted, set `GEMINI_REASONING_MODEL=gemini-3.5-flash-lite` and `GEMINI_VISION_MODEL=gemini-3.5-flash-lite` (with `LOW` thinking) in `.env`, or switch to a paid-billing Gemini API key. |
| `403 PERMISSION_DENIED` on `gemini-embedding-2` | `gemini-embedding-2` requires a paid billing account for single-item calls. Keep `GEMINI_EMBEDDING_MODEL=gemini-embedding-001` in `.env` on free-tier keys. |
| PowerShell blocks `Activate.ps1` | Run `.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000` directly without activating, or run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
| Frontend cannot reach backend (`NETWORK_ERROR`) | Confirm backend is running on port `8000` and `VITE_API_BASE_URL=http://localhost:8000` + `CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173` in `.env`. |
| Reset local database & ingested repos | Stop the backend, delete `data/codesense.db` and `data/repos/`, restart `uvicorn`, and re-run `python scripts/seed_demo_user.py`. |
