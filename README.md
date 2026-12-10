# CodeSense — Multimodal Agentic RAG AI Software Engineering Assistant

CodeSense ingests a public GitHub repository (HTTPS URL or ZIP archive), builds a multimodal knowledge index over source code, documentation, PDFs, diagrams/screenshots, logs, test reports, OpenAPI specs, and SQL schemas, and answers engineering questions with a **bounded, evidence-grounded Agentic RAG loop** where every claim cites a verified file + line range, PDF page, or original image.

### Documentation Index
- **Integration Verification & Runbook (Start Here to Run & Demo):** [docs/INTEGRATION_AND_RUNBOOK.md](docs/INTEGRATION_AND_RUNBOOK.md)
- **System Architecture (PlantUML):** [docs/architecture.puml](docs/architecture.puml)
- **Shared Contracts (Schemas, Disk Layout, REST API, Security):** [docs/SHARED_CONTRACTS.md](docs/SHARED_CONTRACTS.md)
- **Component Documentation:**
  - Backend Core, Auth, Acquisition & REST API (Agent 1): [docs/agent-1-backend-docs.md](docs/agent-1-backend-docs.md)
  - Multimodal Preprocessing & Indexing (Agent 2): [docs/agent-2-preprocessing-indexing-docs.md](docs/agent-2-preprocessing-indexing-docs.md)
  - Retrieval, Agentic RAG & Evaluation Runner (Agent 3): [docs/agent-3-agentic-rag-docs.md](docs/agent-3-agentic-rag-docs.md)
  - Frontend Web UI & Evidence Inspector (Agent 4): [docs/agent-4-frontend-docs.md](docs/agent-4-frontend-docs.md)
- **Evaluation Guide & Target Repo Record:** [evaluation/README.md](evaluation/README.md) · [evaluation/TARGET_REPO.md](evaluation/TARGET_REPO.md)

---

## 1. Architecture Overview

```mermaid
flowchart LR
    UI["Frontend (Agent 4)<br/>React 19 + TS + Vite 6"] -->|JWT + REST| API["Backend Core (Agent 1)<br/>FastAPI + SQLite<br/>Auth, Acquisition, Ownership"]
    API -->|RepositoryManifest| PREP["Preprocessing & Indexing (Agent 2)<br/>AST/Tree-sitter, PyMuPDF, Gemini Vision<br/>Numpy Cosine, Code Graph, Cross-Modal Links"]
    PREP -->|indexes/ per repo| RAG["Agentic RAG (Agent 3)<br/>8 Read-Only Tools, RRF + Graph Expansion<br/>Plan -> Step Loop -> 3-Stage Verifier"]
    API <-->|chat / analyze / generate-tests| RAG
    EVAL["Evaluation Runner (Agent 3)<br/>3 Baselines + Judge"] --> RAG
    PREP -.-> GEM["Google Gemini API<br/>Reasoning / Vision / Embeddings"]
    RAG -.-> GEM
```

| Partition | Owner | Implemented Capabilities |
|---|---|---|
| **1. Auth & Acquisition** | Agent 1 | `bcrypt` salted hashing + HS256 JWT with `jti` logout revocation, HTTPS GitHub cloning (`--depth 1`, no credential prompts, symlinks disabled), Zip-Slip & ZIP-bomb defenses, secret exclusion, atomic `manifest.json` |
| **2. Multimodal Preprocessing** | Agent 2 | Python `ast` + Tree-sitter + regex fallback code parsing (symbols, FastAPI/Flask/Django routes, ORM models), Markdown/RST/Config sections, PyMuPDF page text & image rendering, single-call Gemini Vision OCR + entity/relationship extraction, safe SVG XML parsing, stack-trace & JUnit XML parsing, OpenAPI/SQL extraction, encoding-safe fallback |
| **3. Knowledge & Indexing** | Agent 2 | Stable hash `evidence_id`s, L2-normalized Gemini embeddings (`embeddings.npy`), in-memory code-aware BM25 (`code_tokenize`), NetworkX import/call/route/table graph with reverse dependencies, `VERIFIED` vs `INFERRED` cross-modal linking, health check (`READY` / `PARTIAL_READY` / `FAILED`) |
| **4. Query Planning** | Agent 3 | Deterministic hybrid pre-retrieval seeding, grounded LLM `InvestigationPlan` for chat (with guarded clarification), deterministic plan templates for `/api/analyze` and `/api/generate-tests` |
| **5. Agentic Retrieval** | Agent 3 | 8 read-only sandboxed tools (`vector_search`, `bm25_search`, `symbol_lookup`, `graph_traverse`, `inspect_file`, `cross_modal_links`, `visual_inspect`, `static_security_scan`), RRF + 1-hop graph/cross-modal expansion, modality-diverse token budgeting, untrusted `<untrusted_repo_evidence>` fencing, bounded step loop (`<= 3` iterations) |
| **6. Grounded Response & UI** | Agents 1, 3, 4 | Deterministic citation validation + optional LLM claim verifier + secret output guard (`COMPLETE` / `PARTIAL` / `ABSTAINED`), React UI with clickable `[E#]` citations opening line-highlighted code and original diagram previews + step trace |
| **7. Evaluation Pipeline** | Agent 3 | Reproducible CLI comparing `vector_only`, `hybrid_rag`, and `agentic_rag` across Recall@K, Precision@K, MRR, deterministic citation accuracy, Gemini LLM/Vision Judge, abstention, and prompt-injection resistance |

---

## 2. Technology Stack

| Layer | Technology |
|---|---|
| **Backend & API** | Python 3.12 (3.11–3.13 supported), FastAPI, Uvicorn, Pydantic v2, `pydantic-settings`, synchronous SQLAlchemy 2.0 + SQLite (WAL mode) |
| **Authentication** | `PyJWT` (HS256, `jti` revocation table), `bcrypt` (72-byte ceiling enforced) |
| **AI Provider (Gemini-Only)** | `google-genai` >= 3.8 (single gateway in `backend/app/core/gemini_client.py`) |
| **Parsing & Media** | `ast`, `tree-sitter-language-pack`, `PyMuPDF`, `Pillow`, `PyYAML`, `sqlparse`, `defusedxml`, `chardet` |
| **Retrieval & Graph** | `numpy` exact cosine search, `rank-bm25`, `networkx` |
| **Frontend** | React 19, TypeScript, Vite 6, Tailwind CSS v4, `lucide-react`, `react-markdown` + `remark-gfm` (no raw HTML) |

### Gemini Model Configuration (`.env`)
| Role | Env Var | Default | Notes |
|---|---|---|---|
| **Reasoning LLM** | `GEMINI_REASONING_MODEL`, `GEMINI_REASONING_THINKING_LEVEL` | `gemini-4-hydrogen`, `MEDIUM` | Planning, step decisions, test drafts |
| **Vision / OCR LLM** | `GEMINI_VISION_MODEL`, `GEMINI_VISION_THINKING_LEVEL` | `gemini-4-hydrogen`, `LOW` | Diagram OCR/entities & live visual inspection |
| **Verifier LLM** | `GEMINI_VERIFIER_THINKING_LEVEL` | `LOW` | Optional post-generation claim verification |
| **Failover Model** | `GEMINI_FALLBACK_MODEL`, `GEMINI_FALLBACK_THINKING_LEVEL` | `gemini-3.5-flash-lite`, `LOW` | Automatic Gemini-only failover on 503 spikes or free-tier 429 daily limits (leave empty to disable) |
| **Embeddings** | `GEMINI_EMBEDDING_MODEL`, `GEMINI_EMBEDDING_DIM` | `gemini-embedding-001`, `768` | Works on free & paid keys; `gemini-embedding-2` also supported on paid billing accounts |
| **Evaluation Judge** | `GEMINI_EVAL_JUDGE_MODEL`, `GEMINI_EVAL_JUDGE_THINKING_LEVEL` | `gemini-4-hydrogen`, `MEDIUM` | Correctness, completeness, groundedness, multimodal |

---

## 3. Setup & How to Run

### Prerequisites
- **Python 3.12** (3.11–3.13 supported; `py -3.12`)
- **Node.js 20+** and **npm 10+**
- **Git** (`git --version`)
- **Google Gemini API key** from [Google AI Studio](https://aistudio.google.com/)

### 1. Environment Configuration (`.env`)
```powershell
# From project root (Windows PowerShell)
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python -c "import secrets; print(secrets.token_urlsafe(48))"  # copy into JWT_SECRET_KEY
```
Edit `.env` and set `GEMINI_API_KEY` and `JWT_SECRET_KEY`. `.env` is gitignored; `.env.example` contains placeholders only.

### 2. Install & Run Backend (Terminal 1 — Port `8000`)
```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

# Verify integrated backend offline (8/8 checks)
python scripts/smoke_check.py

# Optional: verify live Gemini connectivity (12 checks)
python scripts/smoke_check.py --live

# Optional: seed prefilled UI demo account (evaluator / CodeSenseEval2026!)
python scripts/seed_demo_user.py

# Start FastAPI server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
- API Health: `http://localhost:8000/api/health`
- Swagger / OpenAPI Docs: `http://localhost:8000/docs`

*(macOS/Linux: `cp -n .env.example .env`, `python3.12 -m venv .venv && source .venv/bin/activate`.)*

### 3. Install & Run Frontend (Terminal 2 — Port `5173`)
```bash
cd frontend
npm ci
npm run dev
```
- Web UI: **`http://localhost:5173`**
- Prefilled demo credentials on Login/Register: username `evaluator`, email `evaluator@codesense.dev`, password `CodeSenseEval2026!`.

---

## 4. REST API Endpoints

Full request/response schemas and error codes: [docs/SHARED_CONTRACTS.md §5](docs/SHARED_CONTRACTS.md). Concrete `curl` examples and observed outputs: [docs/agent-1-backend-docs.md §5](docs/agent-1-backend-docs.md).

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/auth/register` | Public | Register account (`bcrypt` hash) & return HS256 JWT (`201`) |
| `POST` | `/api/auth/login` | Public | Authenticate by username or email & return JWT (`200`) |
| `POST` | `/api/auth/logout` | Bearer | Revoke current JWT `jti` in SQLite (`200`) |
| `GET` | `/api/auth/me` | Bearer | Return authenticated user profile (`200`) |
| `POST` | `/api/repository/ingest` | Bearer | `multipart/form-data`: `github_url` (+ optional `branch`) OR `file` (`.zip`), optional `name` & `include_paths` -> `202 Accepted` |
| `GET` | `/api/repository/{repo_id}/status` | Bearer (owner) | Ingestion status, `HealthCheckResult`, modalities, indexes, limitations & failed files |
| `POST` | `/api/chat` | Bearer (owner) | Multi-turn Agentic RAG Q&A with clarification, verified citations & tool trace |
| `POST` | `/api/analyze` | Bearer (owner) | Targeted analysis: `multimodal_analysis`, `impact_analysis`, `root_cause_analysis`, `security_analysis`, `code_understanding` |
| `POST` | `/api/generate-tests` | Bearer (owner) | Suggested unit tests for manual review (**never auto-executed**) |
| `GET` | `/api/repositories` | Bearer | List repositories owned by authenticated user |
| `GET` | `/api/repository/{repo_id}/artifact` | Bearer (owner) | Read-only line-range JSON (`<= 400` lines) or sandboxed raw image/PDF bytes (`nosniff`, `CSP: sandbox`) |
| `GET` | `/api/conversations/{repo_id}` | Bearer (owner) | Retrieve saved conversation threads, citations & traces |
| `GET` | `/api/health` | Public | Service health & active `real` vs `stub` component status |

All non-2xx errors return a uniform envelope: `{"detail": "...", "error_code": "...", "errors": [...]?}`.

---

## 5. Running the Evaluation Pipeline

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
Outputs `cases.jsonl`, `report.json`, and `report.md` (committed under `evaluation/results/`). See [evaluation/README.md](evaluation/README.md) for metric definitions and pass criteria, and [evaluation/TARGET_REPO.md](evaluation/TARGET_REPO.md) to record the selected open-source repository.

---

## 6. Repository Structure

```text
HCLTech-Hackathon/
├── .env.example                             # Environment template (placeholders only)
├── .gitignore
├── README.md
├── docs/
│   ├── INTEGRATION_AND_RUNBOOK.md           # Integration report, fixes, runbook & troubleshooting
│   ├── SHARED_CONTRACTS.md                  # Frozen cross-agent contracts
│   ├── architecture.puml                    # 7-partition PlantUML architecture diagram
│   ├── agent-1-backend-docs.md              # Backend core & REST API docs
│   ├── agent-2-preprocessing-indexing-docs.md
│   ├── agent-3-agentic-rag-docs.md
│   ├── agent-4-frontend-docs.md
│   └── agents/                              # Original parallel agent task guides
├── backend/
│   ├── requirements.txt
│   ├── scripts/
│   │   ├── smoke_check.py                   # Offline + --live verification suite
│   │   └── seed_demo_user.py                # Idempotent demo user seeder
│   └── app/
│       ├── config.py, interfaces.py, core/, schemas/
│       ├── main.py, db/, auth/, acquisition/, api/
│       ├── preprocessing/, indexing/
│       └── retrieval/, agent/, evaluation/
├── frontend/                                # React 19 + TypeScript + Vite 6 + Tailwind v4
└── evaluation/                              # Answer key template, fixtures, eval guide & results
```

---

## 7. Security & Responsible Engineering

- **Strict repository authorization:** Every repo-scoped endpoint checks ownership (`403 FORBIDDEN_REPO_ACCESS` otherwise); all tools receive `repo_id` from server state only.
- **Hardened acquisition:** HTTPS `github.com/<owner>/<repo>` allowlist, `GIT_TERMINAL_PROMPT=0`, `core.symlinks=false`, timeout; ZIP upload size, uncompressed cap, file-count cap, compression-ratio check, symlink rejection, and Zip-Slip containment.
- **Prompt-injection defense:** Header-only planning, `<untrusted_repo_evidence>` fencing with literal tag neutralization, system-instruction data boundaries, and secret-pattern output redaction.
- **No automatic execution:** Repository code and LLM-generated unit tests are never executed (`manual_review_required=True`, `auto_executed=False`).
- **Sandboxed artifact delivery:** `safe_resolve` containment, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`, and raw-HTML-free Markdown rendering in the frontend.
- **Bounded loops:** Iterations, tool calls, visual calls, evidence tokens, and wall-clock timeout are strictly capped via `.env`.
