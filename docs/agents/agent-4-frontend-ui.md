# Agent 4 Task Guide — Minimal Frontend (React + TypeScript + Vite)

> **Role:** Frontend & evidence-inspector engineer · **Branch:** `agent-4/frontend-ui`
> **Covers:** UI for auth, ingestion + status, chat/analysis/test generation, and evidence inspection (problem statement §8:
> "a minimal interface is sufficient"). Function over polish: the judges must be able to ingest, ask, and *inspect evidence*.
> **Read first:** `docs/SHARED_CONTRACTS.md` §3.1 and §5, `backend/app/schemas/{auth,repository,rag,evidence}.py`.

## 1. Rules
1. `git checkout main && git pull && git checkout -b agent-4/frontend-ui`.
2. Create/edit ONLY `frontend/` and `docs/agent-4-frontend-docs.md`.
3. Stack: React 19 + TypeScript + Vite, Tailwind CSS v4 (`@tailwindcss/vite`), `lucide-react`, `react-markdown` +
   `remark-gfm` (**no `rehype-raw`**, never `dangerouslySetInnerHTML`: answers contain untrusted repository text).
   No state libraries, routers or component kits. `vite.config.ts`: `envDir: '..'`, port 5173.
4. Types in `src/types/api.ts` mirror the Pydantic models exactly. Enums are string-literal unions of the enum **values**:
   `IngestionStatus = "QUEUED"|"ACQUIRING"|"PREPROCESSING"|"INDEXING"|"READY"|"PARTIAL_READY"|"FAILED"`,
   `ResponseStatus = "COMPLETE"|"PARTIAL"|"ABSTAINED"|"NEEDS_CLARIFICATION"`, `InvestigationType`, `Modality`
   (includes `"config"` and `"finding"`), `ToolName` (includes `"cross_modal_links"`), `FindingSeverity`, `FileCategory`
   (includes `"config"`), `ErrorCode`. `Optional[...]` fields are `T | null` (FastAPI serializes None as `null`).
5. List endpoints return wrapper objects (`{repositories: [...]}`, `{repo_id, conversations: [...]}`) — never arrays.
6. Errors: every non-2xx body is `{detail: string, error_code: ErrorCode, errors?: unknown[]}`; show `detail`;
   on `401` clear the token and return to login; on `503 LLM_UNAVAILABLE` show "Gemini API key not configured".
7. Test-light: `npm run build` must pass before each commit (zero TS errors). Commit + push after every phase.
8. Mock mode (`VITE_USE_MOCK_API=true`) only in `src/api/mockApi.ts`, returning objects typed with the same interfaces;
   default `false`. Mock data must include an image citation and a `PARTIAL` response so those views get built.

## 2. Phases

### Phase 1 — Scaffold, types, API client (≈45 min)
`package.json` (dev/build/preview), `vite.config.ts`, `tsconfig.json`, `index.html`, `src/index.css`, `src/types/api.ts`,
`src/api/client.ts` (token in `localStorage` key `codesense_token`; `Authorization: Bearer`; JSON + multipart helpers;
methods: `register, login, logout, me, ingestGithub(url, branch?, name?, includePaths?), ingestZip(file, name?, includePaths?),
getStatus, listRepositories, getArtifactText(repoId, path, start, end, source), getArtifactBlobUrl(repoId, path, source)`
(authenticated `fetch` → `URL.createObjectURL`, revoke on unmount), `chat, analyze, generateTests, getConversations`),
`src/api/mockApi.ts`.
Commit: `feat(agent-4): phase 1 - scaffold, api types, typed client`

### Phase 2 — Auth + shell (≈30 min)
`AuthPage` (login/register tabs; client-side rules match `RegisterRequest`: username `^[a-zA-Z0-9_.-]{3,64}$`, password
8–72 chars), `App` gate, `AppShell` (header with repo selector + status badge + logout; tabs: Chat · Analysis · Tests · Repo
status; right-hand Evidence panel).
Commit: `feat(agent-4): phase 2 - auth flow and workspace shell`

### Phase 3 — Ingestion + status (≈40 min)
`IngestPanel` (GitHub URL + optional branch/name/include paths, or ZIP upload), `RepoStatus` polling
`GET /api/repository/{id}/status` every 2.5 s until `READY`/`PARTIAL_READY`/`FAILED`: status badge, commit/branch/licence,
category counts, modality and index readiness flags, coverage, counts, limitations and failed-files table (first 50).
Commit: `feat(agent-4): phase 3 - repository ingestion and status`

### Phase 4 — Chat, analysis, tests, evidence inspector (≈90 min)
- `EvidencePanel` (demo centrepiece): citations list (tag, modality, path, lines/page, snippet); clicking a citation loads
  `/artifact` — text: line-numbered view with `start_line..end_line` highlighted (request ±15 lines of context);
  images (`artifact_ref` + `artifact_root` as `source`): rendered `<img>` from the blob URL; PDF: show page number + snippet.
  "Trace" tab: `tool_trace` table (iteration, tool, arguments JSON, results, ms, ok/error) and `budget_usage`.
- `ChatView`: conversation list + messages; Markdown answer; `[E#]` tags rendered as clickable pills (replace with a
  custom `a` link like `#cite-E3` via a small remark step or text split — no raw HTML); status + investigation-type badges;
  limitations and `unsupported_claims_removed` callouts; clarification banner for `NEEDS_CLARIFICATION` that resends the
  original query with `clarification_response` and the same `conversation_id`.
- `AnalysisView`: `analysis_type` selector (`multimodal_analysis` = architecture/diagram-to-code consistency, `impact_analysis`,
  `root_cause_analysis` with a textarea for pasted logs, `security_analysis`, `code_understanding`), summary + severity-
  coloured finding cards with citation pills.
- `TestsView`: `target_path`, `symbol_name`, framework selector, notes; amber "not executed — manual review only" banner;
  explanation, test-case cards, full code block with Copy button.
Commit: `feat(agent-4): phase 4 - chat, analysis, tests and evidence inspector`

### Phase 5 — Docs (≈20 min)
`docs/agent-4-frontend-docs.md`: setup, env vars, component map, demo walkthrough (ingest → status → cross-modal question →
click image + code citations → analysis → tests), limitations.
Commit: `docs(agent-4): phase 5 - frontend documentation`

**Out of scope (do not build):** dark/light theme switching, zoom modals, downloads, charts, evaluation dashboards,
syntax highlighting libraries, websocket streaming.

## 3. Ready-to-merge checklist
- [ ] `npm run build` exits 0; `VITE_USE_MOCK_API=false` by default.
- [ ] Types match `backend/app/schemas` (spot-check `ChatResponse`, `Citation`, `RepositoryStatusResponse`, `ErrorResponse`).
- [ ] Code AND image citations open the original evidence through `/api/repository/{id}/artifact` with the Bearer token.
- [ ] No raw HTML rendering of answers or repository content.
