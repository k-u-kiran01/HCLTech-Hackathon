# Agent 4 — Frontend Documentation (`codeSense` Web UI)

> **Owner:** Agent 4 (`agent-4/frontend-ui`)
> **Owned Paths:** `frontend/`, `docs/agent-4-frontend-docs.md`
> **Stack:** React 19 + TypeScript + Vite 6 + Tailwind CSS v4 (`@tailwindcss/vite`) + `lucide-react` + `react-markdown` + `remark-gfm`

---

## 1. Setup & Run

Prerequisites: Node.js 20+ and npm 10+.

```bash
cd frontend
npm install
npm run dev        # Starts Vite dev server on http://localhost:5173
```

Production build check (zero TypeScript errors required):

```bash
cd frontend
npm run build      # Runs `tsc -b && vite build`
npm run preview    # Serves built bundle locally
```

---

## 2. Environment Variables

`frontend/vite.config.ts` sets `envDir: '..'`, so Vite automatically reads `VITE_*` variables from the project root `.env` file (see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `VITE_API_BASE_URL` | `http://localhost:8000` | Backend FastAPI base URL |
| `VITE_USE_MOCK_API` | `false` | Set `true` only for offline frontend-only demos using `src/api/mockApi.ts` |

---

## 3. Prefilled Evaluator Demo Credentials

For smooth live presentations to evaluators, `AuthPage` pre-fills the login and registration forms with the following sample credentials (which comply with `RegisterRequest`: username `^[a-zA-Z0-9_.-]{3,64}$`, valid email, password 8–72 chars):

| Field | Value |
|---|---|
| **Username** | `evaluator` |
| **Email** | `evaluator@codesense.dev` |
| **Password** | `CodeSenseEval2026!` |

> **Backend Handoff Note:** Ensure the backend demo/seed script provisions this user (or allow evaluators to click **Register** with the same prefilled values on first run). A **Refill** button on `AuthPage` restores these credentials at any time.

---

## 4. Component Map

| File | Responsibility |
|---|---|
| `frontend/src/types/api.ts` | Strict TypeScript mirrors of `backend/app/schemas/{auth,repository,rag,evidence}.py` + artifact & health responses |
| `frontend/src/api/client.ts` | Typed REST client (`localStorage` key `codesense_token`, `Authorization: Bearer`, JSON + multipart helpers, authenticated `getArtifactBlobUrl` with object URL creation, `401` auto-logout, `503 LLM_UNAVAILABLE` friendly notice) |
| `frontend/src/api/mockApi.ts` | Typed offline mock backend (activated **only** when `VITE_USE_MOCK_API=true`); includes image citation SVG blob, PDF citation, `PARTIAL` response with removed claims, and `NEEDS_CLARIFICATION` flow |
| `frontend/src/index.css` | Tailwind CSS v4 `@theme` design tokens matching the Stitch `codeSense` light workspace palette (`#903F00` primary, `#006A61` secondary, `#F8FAF9` surface, `#FFFFFF` cards, Plus Jakarta Sans / Rubik / Red Hat Mono) |
| `frontend/src/components/AuthPage.tsx` | Login & Register tabs, client-side validation mirroring `RegisterRequest`, prefilled evaluator demo credentials card |
| `frontend/src/components/AppShell.tsx` | Sticky top bar (repo selector, live `IngestionStatusBadge`, Chat/Analysis/Tests/Repo Status tabs, Evidence toggle, logout) + responsive split-pane workspace |
| `frontend/src/components/StatusBadge.tsx` | Shared badges for `IngestionStatus`, `ResponseStatus`, `InvestigationType`, `Modality`, and `FindingSeverity` |
| `frontend/src/components/IngestPanel.tsx` | GitHub HTTPS URL (`github_url`, `branch`, `name`, `include_paths`) and `.zip` multipart upload forms (`POST /api/repository/ingest`) |
| `frontend/src/components/RepoStatus.tsx` | Automatic 2.5s polling of `GET /api/repository/{id}/status` until `READY`/`PARTIAL_READY`/`FAILED`; commit/branch/licence, parser coverage, counts, modality & index flags, category breakdown, limitations, and failed-files table (first 50) |
| `frontend/src/components/MarkdownWithCitations.tsx` | Safe Markdown renderer (`react-markdown` + `remark-gfm`, **no `rehype-raw`**, no `dangerouslySetInnerHTML`); converts prose `[E#]` tags into clickable citation pill buttons while preserving code blocks |
| `frontend/src/components/EvidencePanel.tsx` | Right-hand demo centrepiece: Citations tab (line-numbered text viewer with `±15` lines context and `start_line..end_line` highlight; authenticated `<img>` blob preview with automatic `URL.revokeObjectURL`; PDF page + verbatim excerpt) and Trace tab (`budget_usage` KPIs + `tool_trace` table) |
| `frontend/src/components/ChatView.tsx` | Conversation thread selector (`GET /api/conversations/{repo_id}`), grounded Q&A stream, status/investigation badges, inline citation pills, limitations & `unsupported_claims_removed` callouts, and `NEEDS_CLARIFICATION` reply banner |
| `frontend/src/components/AnalysisView.tsx` | Structured analysis runner (`POST /api/analyze`) for `multimodal_analysis`, `impact_analysis`, `root_cause_analysis` (with logs/stack-trace textarea), `security_analysis`, and `code_understanding`; severity-colored finding cards with citation pills |
| `frontend/src/components/TestsView.tsx` | Unit test draft generator (`POST /api/generate-tests`) with target path, symbol, framework selector, focus notes, prominent amber "Not executed — manual review only" banner, test-case cards, and full code block with Copy button |

---

## 5. Evaluator Demo Walkthrough

1. **Sign In:** Open `http://localhost:5173`. The login form is prefilled with `evaluator` / `CodeSenseEval2026!`. Click **Sign In to Workspace** (or switch to **Register** if seeding on first boot).
2. **Ingest Repository:** In the **Repo Status** tab, either paste an HTTPS GitHub URL (with optional `branch` and `include_paths`) or switch to **Upload .zip** and select the evaluation archive snapshot. Click **Analyze Repo**.
3. **Monitor Indexing Status:** Watch `RepoStatus` poll `GET /api/repository/{id}/status` every 2.5 s across `QUEUED → ACQUIRING → PREPROCESSING → INDEXING → READY` (or `PARTIAL_READY`). Review parser coverage, modality availability (`Code`, `Docs`, `PDFs`, `Images`, `Logs & Tests`, `API & SQL`), index readiness flags, category counts, and any limitations or failed files.
4. **Ask a Cross-Modal Question:** Switch to the **Chat** tab and ask a question linking an architecture diagram or screenshot to source code (e.g., *"How does the architecture diagram compare to the actual code implementation?"*).
5. **Inspect Image & Code Citations:**
   - Click an inline **`[E#]`** pill pointing to a **code file** — the right-hand **Evidence Inspector** fetches `/api/repository/{id}/artifact` with the Bearer token, loads ±15 lines of surrounding context, and highlights `start_line..end_line`.
   - Click an **`[E#]`** pill pointing to an **image/diagram** — the Evidence Inspector fetches the raw bytes via authenticated `fetch` → `URL.createObjectURL` and renders the original diagram alongside extracted OCR/visual context.
   - Switch the Evidence Inspector to the **Trace** tab to show evaluators the exact read-only agent tool calls, arguments, latencies, and token budget usage.
6. **Run Structured Analysis:** Switch to the **Analysis** tab, choose `multimodal_analysis` (or `root_cause_analysis` with pasted logs, or `security_analysis`), enter a target, and run. Click citation pills directly on severity-colored finding cards to jump straight to supporting evidence.
7. **Generate Unit Test Drafts:** Switch to the **Tests** tab, specify a `target_path` and optional `symbol_name`/framework, and generate tests. Verify the amber **"Not executed — manual review only"** safety banner, inspect test-case cards, and use **Copy Code**.

---

## 6. Security & Contract Notes

- **Untrusted repository text safety:** All LLM answers and excerpts are rendered via `react-markdown` + `remark-gfm` **without** `rehype-raw`, and `dangerouslySetInnerHTML` is never used. Non-HTTP(S) markdown links are stripped to plain text.
- **Authenticated media loading:** Image and artifact previews are never loaded via unauthenticated `<img src="http://...">` tags; `apiClient.getArtifactBlobUrl` sends `Authorization: Bearer <token>`, creates an ephemeral object URL, and `EvidencePanel` revokes it on citation change or unmount.
- **Error contract:** All non-2xx responses parse `ErrorResponse { detail, error_code, errors? }`. HTTP `401` clears `codesense_token` and returns to `AuthPage`; HTTP `503` with `error_code === "LLM_UNAVAILABLE"` displays `"Gemini API key not configured"`.

---

## 7. Known Limitations & Out of Scope

Per the Agent 4 specification, the following are intentionally out of scope for the minimal hackathon interface:
- Dark/light theme switching
- Image zoom modals and file downloads
- Interactive charts / evaluation dashboards
- Third-party syntax highlighting libraries (plain monospace line-numbered viewer is used)
- WebSocket / SSE streaming responses (standard request/response with loading states)
