# Agent 4 Task Guide — Frontend Web Application (React + TypeScript + Vite)

> **Role:** Frontend & Interactive Evidence Inspector Engineer  
> **Git Branch:** `agent-4/frontend-ui`  
> **PlantUML Coverage:** User Interface across Partition 1 (Auth & Repo Ingestion), Partition 4 (Query, Clarification & Mode Selection), and Partition 6 (Grounded Answer Display, Original Evidence/Image Inspector, Tool Execution Trace & Test Review)  
> **Prerequisites:** Read `docs/SHARED_CONTRACTS.md` (especially Section 5 REST API Contract) and `backend/app/schemas/*` before writing any code.

---

## 1. Rules & Strict Boundaries

1. **Create your own branch from `main` immediately:**
   ```bash
   git checkout main
   git pull origin main
   git checkout -b agent-4/frontend-ui
   ```
2. **Allowed Paths (Create/Edit ONLY inside these):**
   - `frontend/` (entire directory — Vite config, `package.json`, `index.html`, `src/**`)
   - `docs/agent-4-frontend-docs.md`
3. **DO NOT MODIFY Frozen Shared Files or Backend Paths:**
   - Do NOT edit `.env.example`, `README.md`, `docs/SHARED_CONTRACTS.md`, or anything inside `backend/`.
4. **Tech Stack (Clean, Minimal, Functional — Problem Statement Section 8):**
   - React 19 + TypeScript + Vite
   - Tailwind CSS + `lucide-react` icons
   - `react-markdown` + `remark-gfm` for clean rendering of grounded answers, tables, and code blocks
   - Native `fetch` typed API client reading `import.meta.env.VITE_API_BASE_URL` (default `http://localhost:8000`) and `import.meta.env.VITE_USE_MOCK_API` (default `false`, can toggle `true` during standalone development before Agent 1 merges!)
   - Configure `vite.config.ts` with `envDir: '..'` so Vite automatically reads `VITE_*` variables from the project root `.env`!
5. **No Unit Tests Initially:** Do NOT set up Vitest/Jest/Playwright test suites. Verify each phase using `npm run build` (TypeScript + Vite check) and visual inspection in the browser.
6. **Commit & Push After Every Phase:** Follow the exact phase commits below.

---

## 2. Phase-by-Phase Execution Plan

### Phase 1: Vite + React + TypeScript + Tailwind Scaffold, Shared Types & Typed API Client
**Goal:** Scaffold `frontend/`, mirror all frozen backend schemas in TypeScript, and build a clean typed API client (plus optional mock mode for parallel development).

**Files to Create inside `frontend/`:**
- `frontend/package.json` (scripts: `dev`, `build`, `preview`; dependencies: `react`, `react-dom`, `lucide-react`, `react-markdown`, `remark-gfm`; devDependencies: `vite`, `@vitejs/plugin-react`, `typescript`, `@types/react`, `@types/react-dom`, `tailwindcss`, `@tailwindcss/vite`)
- `frontend/vite.config.ts` (sets `envDir: '..'`, Tailwind plugin, dev server on port `5173`)
- `frontend/tsconfig.json`, `frontend/index.html`, `frontend/src/index.css`
- `frontend/src/types/api.ts`
  - Exact 1-to-1 TypeScript interfaces matching every schema in `backend/app/schemas/` (`auth.py`, `repository.py`, `evidence.py`, `rag.py`):
    - `UserPublic`, `TokenResponse`, `RegisterRequest`, `LoginRequest`
    - `IngestionStatus`, `FileCategory`, `HealthCheckResult`, `RepositoryIngestResponse`, `RepositoryStatusResponse`, `RepositoryListResponse`
    - `Modality`, `InvestigationType`, `ToolName`, `ToolCallTrace`, `Citation`, `AnalysisFinding`, `BudgetUsage`
    - `ChatRequest`, `ChatResponse`, `AnalyzeRequest`, `AnalyzeResponse`, `GenerateTestsRequest`, `GenerateTestsResponse`, `ConversationHistoryResponse`
- `frontend/src/api/client.ts`
  - Manages JWT token in `localStorage` (`codesense_token`), attaches `Authorization: Bearer <token>`, handles `401` auto-logout cleanly, and parses standardized `{"detail", "error_code"}` backend errors.
  - Exposes typed methods for EVERY endpoint in `docs/SHARED_CONTRACTS.md` Section 5:
    - `register()`, `login()`, `logout()`, `getMe()`
    - `ingestGithubRepo(githubUrl, branch?, name?)`, `ingestZipRepo(file, name?)` (using `FormData` against `POST /api/repository/ingest`)
    - `getRepoStatus(repoId)`, `listRepositories()`
    - `getArtifactSnippet(repoId, path, startLine?, endLine?)`, `fetchArtifactBlobUrl(repoId, path, source?)` (authenticated fetch returning an object URL so `<img src=...>` works cleanly with Bearer JWT!)
    - `sendChat(req)`, `runAnalysis(req)`, `generateTests(req)`, `getConversations(repoId)`
- `frontend/src/api/mockApi.ts`
  - Lightweight realistic mock responder activated ONLY when `VITE_USE_MOCK_API=true` so Agent 4 can build and verify every UI view while Agents 1–3 work in parallel.

**Verification:** Run `npm run build` inside `frontend/` (after user installs Node deps) and verify clean TypeScript compilation.

**Commit:**
```bash
git add frontend
git commit -m "feat(agent-4): phase 1 - vite react typescript scaffold, api types, and typed backend client"
git push -u origin agent-4/frontend-ui
```

---

### Phase 2: Authentication Screens & Application Shell (Partition 1 UI)
**Goal:** Build Login/Register pages, AuthContext, session persistence, logout button, and a clean workspace layout with repository switcher sidebar.

**Files to Create inside `frontend/src/`:**
- `context/AuthContext.tsx` — loads current user via `/api/auth/me` on mount, exposes `user`, `token`, `login`, `register`, `logout`, and clear error states.
- `components/AuthPage.tsx` — tabbed Login / Register card with validation (username/email/password rules matching `RegisterRequest`), clear error banners, and CodeSense branding.
- `components/AppShell.tsx` — clean dark/slate developer-focused workspace header (selected repo pill, status badge, user badge, Logout button), left sidebar (repositories list + "+ Ingest Repository" button + workspace navigation tabs: **Chat**, **Engineering Analysis**, **Test Generator**, **Repo Health**), and responsive main + right-hand **Evidence Inspector** drawer/panel.
- `App.tsx` — gates main workspace behind authenticated session.

**Verification:** Confirm login/register/logout transitions cleanly and `npm run build` succeeds.

**Commit:**
```bash
git add frontend/src
git commit -m "feat(agent-4): phase 2 - authentication flow, session context, and workspace shell"
git push origin agent-4/frontend-ui
```

---

### Phase 3: Repository Ingestion Modal/Page & Live Health Status Dashboard (Partition 1 & 3 UI)
**Goal:** Let users ingest either a public GitHub URL or upload a ZIP archive, poll live ingestion progress, and inspect full repository health, modality coverage, limitations, and failed files.

**Files to Create inside `frontend/src/`:**
- `components/IngestRepositoryPanel.tsx`
  - Two clean tabs: **Public GitHub URL** (URL input + optional branch + optional display name) and **ZIP Archive Upload** (drag-and-drop / file picker accepting `.zip` with client-side size hint).
  - Submits `POST /api/repository/ingest`, displays immediate feedback, and selects the newly created repository.
- `components/RepoHealthDashboard.tsx`
  - Polls `GET /api/repository/{repo_id}/status` automatically every 2.5 seconds while status is `QUEUED`, `ACQUIRING`, `PREPROCESSING`, or `INDEXING`; stops polling upon reaching `READY`, `PARTIAL_READY`, or `FAILED`.
  - Displays:
    - Color-coded status badge (`READY` green, `PARTIAL_READY` amber, `FAILED` red, in-progress spinner)
    - Snapshot metadata: commit SHA, branch, license, file count breakdown by `FileCategory`
    - **Modality Availability** indicators (Code, Docs, PDFs, Images, Logs/Tests, API/SQL)
    - **Index Readiness** indicators (FAISS Vector, BM25, Code Graph, Cross-Modal Links, Evidence Store)
    - **Parser Coverage** progress bar, total `EvidenceObject`s, symbols, graph edges, cross-modal links
    - Explicit **Limitations & Failed Files** collapsible table (crucial for transparent `PARTIAL_READY` / `FAILED` reporting!)

**Verification:** Test ingest form submission, live status transitions, and `PARTIAL_READY`/`FAILED` rendering.

**Commit:**
```bash
git add frontend/src
git commit -m "feat(agent-4): phase 3 - repository ingestion (github url and zip) and live health dashboard"
git push origin agent-4/frontend-ui
```

---

### Phase 4: Agentic Chat, Clarification Loop, Engineering Analysis, Test Review & Multimodal Evidence Inspector (Partition 4 & 6 UI)
**Goal:** Build the core interactive experience where judges and developers ask questions, run targeted engineering investigations, review generated unit tests, and click ANY citation to inspect the original code lines or diagram image!

**Files to Create inside `frontend/src/`:**
- `components/EvidenceInspector.tsx` *(Right-hand side panel — THE centerpiece for hackathon demos!)*
  - **Citations Tab:** Lists verified `[E#]` citations with modality pill (`code`, `image`, `pdf`, `log`, `api_spec`, `sql_schema`, `documentation`), file path, line range / page number, and snippet.
  - **Original Source / Visual Preview:** Clicking a citation calls `GET /api/repository/{repo_id}/artifact`:
    - For **code / docs / logs / SQL**: renders a line-numbered code viewer highlighting `start_line..end_line`!
    - For **images / diagrams (`artifact_ref`)**: fetches authenticated image blob and renders the original architecture diagram / ERD / UI screenshot inline with zoom modal!
  - **Tool Execution Trace Tab:** Visual timeline of `tool_trace` entries (`iteration`, `tool_name`, `arguments`, `results_count`, `duration_ms`, success/error badge) + `BudgetUsage` summary (iterations, tool calls, tokens, latency).
- `components/ChatWorkspace.tsx`
  - Loads conversation history (`GET /api/conversations/{repo_id}`) and supports starting a new conversation.
  - Multi-turn chat message list rendering Markdown answers (`react-markdown` + `remark-gfm`), investigation-type badge, status badge (`COMPLETE` / `PARTIAL` / `ABSTAINED` / `NEEDS_CLARIFICATION`), clickable `[E#]` citation pills that immediately open that exact citation in `EvidenceInspector`, plus collapsible **Limitations** & **Unsupported Claims Removed** callout when present.
  - **Clarification Banner:** When `status === "NEEDS_CLARIFICATION"`, displays `clarification_question` and sends the user's follow-up as `clarification_response` alongside the original query & `conversation_id`.
- `components/AnalysisWorkspace.tsx`
  - Dedicated panel for `POST /api/analyze` supporting quick mode tabs:
    - **Multimodal / Architecture Consistency** (`multimodal_analysis`)
    - **Impact Analysis** (`impact_analysis`)
    - **Root Cause Analysis** (`root_cause_analysis` — accepts pasted error logs / stack traces!)
    - **Security Analysis** (`security_analysis`)
    - **Code Flow Understanding** (`code_understanding`)
  - Renders executive `summary` + severity-coded `AnalysisFinding` cards (`critical`/`high`/`medium`/`low`/`info`) with clickable citations feeding `EvidenceInspector`.
- `components/TestGeneratorWorkspace.tsx`
  - Dedicated panel for `POST /api/generate-tests`: inputs for `target_path`, optional `symbol_name`, optional `testing_framework` selector (`Auto`, `pytest`, `unittest`, `jest`, `vitest`), and `focus_notes`.
  - Prominent amber **Safety Notice Banner** ("Suggested unit tests are for manual review only — NEVER auto-executed").
  - Displays `target_behavior_explanation`, individual `test_cases` cards, and a full copyable code panel (`full_test_code` with one-click Copy button and Download `.py`/`.ts` button) + clickable source citations.

**Verification:** Run `npm run build` and verify every view (Chat, Clarification, Analysis, Test Generator, Evidence Inspector with code + image preview + Tool Trace) works cleanly in both mock mode and against live FastAPI.

**Commit:**
```bash
git add frontend/src
git commit -m "feat(agent-4): phase 4 - agentic chat, analysis modes, test generator, and multimodal evidence inspector"
git push origin agent-4/frontend-ui
```

---

### Phase 5: User-Readable Frontend Documentation
**Goal:** Document UI features, local setup, mock vs. live API toggling, and walkthrough screenshots/flows for teammates and judges.

**File to Create:**
- `docs/agent-4-frontend-docs.md` covering:
  - Frontend architecture & component hierarchy
  - Environment configuration (`VITE_API_BASE_URL`, `VITE_USE_MOCK_API`)
  - Walkthrough of every user workflow (Auth -> Ingest -> Health Monitor -> Chat & Clarification -> Multimodal Evidence Inspection -> Engineering Analysis -> Safe Test Review)
  - Known limitations & browser compatibility notes

**Commit:**
```bash
git add docs/agent-4-frontend-docs.md
git commit -m "docs(agent-4): phase 5 - add user-readable frontend documentation"
git push origin agent-4/frontend-ui
```

---

## 3. Integration Readiness Checklist
Before signaling ready to merge into `main`:
- [ ] `VITE_USE_MOCK_API` defaults to `false` and `VITE_API_BASE_URL` defaults to `http://localhost:8000`.
- [ ] Every API request/response type in `frontend/src/types/api.ts` matches `docs/SHARED_CONTRACTS.md` Section 5.
- [ ] Clicking both code citations AND image/diagram citations displays the original repository evidence via `/api/repository/{repo_id}/artifact` with Bearer auth.
- [ ] `npm run build` exits with code 0 and zero TypeScript errors.
- [ ] Zero edits outside `frontend/` and `docs/agent-4-frontend-docs.md`.
