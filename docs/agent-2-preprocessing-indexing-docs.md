# Agent 2 Documentation — Multimodal Preprocessing, Knowledge Construction & Indexing

> **Owner:** Agent 2 (`agent-2/preprocessing-indexing`)
> **Covers:** Partition 2 (`backend/app/preprocessing/`) and Partition 3 (`backend/app/indexing/`).
> **Contract reference:** `docs/SHARED_CONTRACTS.md` (§2–§4).

---

## 1. Architecture Overview

`app.indexing.pipeline.IngestionPipeline` implements `app.interfaces.IngestionPipelineProtocol` with a zero-argument constructor so `load_ingestion_pipeline()` automatically switches `COMPONENT_STATUS["ingestion"]` from `"stub"` to `"real"`.

Pipeline execution stages (synchronous, executed inside Agent 1's background worker thread or the standalone dev CLI):

1. `status_callback(repo_id, PREPROCESSING, None, ...)`
2. **Deterministic Parsing** (`ThreadPoolExecutor(settings.ingestion_worker_threads)`): per-file sandboxed `safe_resolve(..., root="source")` + symlink rejection + category dispatch + automatic `fallback_parser` salvage on text-parser errors.
3. **Visual Parsing** (`visual_parser.py`): filters, ranks, caps, and processes repository images (`FileCategory.IMAGE`) plus image-heavy rendered PDF pages (`artifacts/pdf_pages/<stem>_p<N>.png`) using Gemini Vision for rasters and deterministic `defusedxml` extraction (+ optional text-only relationship inference) for SVGs.
4. `status_callback(repo_id, INDEXING, None, ...)`
5. **Evidence Store** (`evidence_store.py`): deduplicates and atomically writes `indexes/evidence.json`.
6. **Vector Index** (`vector_index.py`): embeds chunks in modality priority order with `gemini_client.embed_texts(..., task_type="RETRIEVAL_DOCUMENT")` and atomically writes `embeddings.npy`, `embedding_ids.json`, and `index_meta.json`.
7. **Code Graph** (`code_graph.py`): resolves `DEFINES`, `IMPORTS`, `CALLS`, `INHERITS`, `ROUTES_TO`, and `REFERENCES_TABLE` edges, computes `module_dependencies` and `reverse_dependencies`, and writes `indexes/graph.json`.
8. **Cross-Modal Linker** (`cross_modal_linker.py`): links API specs, SQL schemas, logs/test reports, docs/PDFs, and images to code files and symbols (deterministic `VERIFIED` first, token-overlap `INFERRED`, optional single batched `CrossModalResolution` call), writing `indexes/cross_modal_links.json`.
9. **Health Check** (`health_check.py`): computes coverage, modality availability, index readiness, limitations, failed files, and final status (`READY | PARTIAL_READY | FAILED`), then calls `status_callback(repo_id, health.status, health, None)`.

---

## 2. Supported Formats, Parsers & Modality Mapping

| `FileCategory` | Parser Module | Target `Modality` | Extraction Strategy |
|---|---|---|---|
| `source_code` | `preprocessing/code_parser.py` | `code` (`metadata["is_test"]=True` for test files) | Python `ast` (module/class header/function/method chunks, imports, calls, FastAPI/Flask/Django routes, Django/SQLAlchemy `TABLE` models). Other languages via `tree_sitter_language_pack` (supports v0.7 `get_parser` and v2 `get_language`) with automatic language-aware regex declaration fallback. |
| `documentation` | `preprocessing/doc_parser.py` | `documentation` | Markdown (`#` headings) and RST (underlined headings) split by section with breadcrumb `summary`; plain text split by paragraph windows; collects local `![..](path)`, `<img src>`, and `.. image::` references into `metadata["image_refs"]`. |
| `config` | `preprocessing/doc_parser.py` | `config` | Whole-file chunk when ≤ `chunk_max_chars`; otherwise split by top-level YAML/JSON keys or TOML/INI `[section]` headers. |
| `pdf` | `preprocessing/doc_parser.py` | `pdf` (+ `image` for rendered pages) | PyMuPDF (`pymupdf`/`fitz`) per-page text chunks capped at `max_pdf_pages_per_file` with `page_number` and `artifact_ref=<pdf>`. Pages with `< 200` chars of text and embedded image area `> 30%` are rendered at 150 dpi into `artifacts/pdf_pages/<pdf_stem>_p<N>.png` and queued for `visual_parser`. |
| `image` | `preprocessing/visual_parser.py` | `image` | Raster (`png/jpg/jpeg/webp`) via Pillow validation/downscaling + Gemini Vision structured output; SVG via deterministic `defusedxml` label extraction (+ optional single text-only Gemini relationship inference if ≥ 3 labels). Never sends raw SVG as an image. |
| `log` | `preprocessing/log_test_parser.py` | `log` | Error-block grouping (`ERROR`/`FATAL`/`CRITICAL`/`Exception`/`Traceback`/`*Error:`/`panic:` + stack/indented continuation lines + ±2 context lines, merging overlaps); extracts Python/Java/JS/Go stack frames into `metadata["stack_frames"]` and function names into `symbol_names`. |
| `test_report` | `preprocessing/log_test_parser.py` | `test_report` | JUnit XML via `defusedxml.ElementTree` (one chunk per failing/erroring `<testcase>` with failure message, trace, and extracted `stack_frames`; summary chunk if 0 failures); pytest/generic JSON report support; text fallback. |
| `api_spec` | `preprocessing/api_sql_parser.py` | `api_spec` | OpenAPI 3.x / Swagger 2.x YAML/JSON: one chunk per `METHOD /path` with `operationId`, summary, parameters, requestBody, responses → `ENDPOINT` symbols (`route`). |
| `sql_schema` | `preprocessing/api_sql_parser.py` | `sql_schema` | `sqlparse` + DDL regex: one chunk per `CREATE TABLE` with extracted columns, PKs, FKs → `TABLE` symbols and `REFERENCES_TABLE` edges. |
| *Primary parser failure* | `preprocessing/fallback_parser.py` | Mapped from `FileCategory` | UTF-8 → `chardet` decode (`errors="replace"`), fixed-window line chunks, always records `FailedFileRecord(fallback_applied=True)`. |

All file paths and `artifact_ref` values are normalized via `app.core.storage.normalize_rel_path`, and every filesystem read checks `safe_resolve` and rejects symlinks. Repository code is never executed.

---

## 3. Code-Aware Chunking Rules

* **Single source of truth for budgets:** `settings.chunk_max_chars` (default `2400`) and `settings.chunk_overlap_chars` (default `250`).
* **Symbol boundaries preserved:** Small functions and methods are never split; distinct files are never merged.
* **Python class representation:** Each class emits a compact **class header chunk** (decorators, signature, docstring, class fields, `Meta`, and method signature list) while each method gets its own chunk, avoiding duplicate full-class payloads.
* **Oversized chunk splitting (`split_lines_with_overlap`):** Splits strictly on line boundaries with `chunk_overlap_chars` of trailing line overlap, exact 1-based `start_line`/`end_line`, identical `symbol_ids`/`symbol_names`, and distinct `part` indices passed into `make_evidence_id(file_path, start_line, end_line, page_number, part, kind)`.
* **Provenance guarantees:**
  * Every text chunk carries exact 1-based `start_line` and `end_line`.
  * Every PDF chunk carries 1-based `page_number` and `artifact_ref=<pdf_path>` (`artifact_root="source"`).
  * Every visual chunk carries `artifact_ref` and `artifact_root` (`"source"` for repo images, `"artifacts"` for rendered PDF pages) plus `page_number` when derived from a PDF.

---

## 4. Visual Parser: Prompt, Schema & Filtering

* **Filtering:**
  * Skips raster images smaller than `64×64` px (Pillow).
  * Skips decorative filenames matching `logo|badge|icon|favicon|avatar|banner` (repo images only; never skips rendered PDF pages).
* **Ranking & Cap:**
  1. Tier 0: Images referenced from documentation/README (`metadata["image_refs"]`).
  2. Tier 1: Rendered PDF pages and paths matching `arch|diagram|flow|erd|er_|schema|model|sequence|screenshot|docs/`.
  3. Tier 2: All remaining repository images.
  * Capped at `settings.max_visual_files_per_repo` (default `40`); truncation is recorded in `HealthCheckResult.limitations`.
* **Raster preprocessing:** Downscaled with `Image.Resampling.LANCZOS` so the longest side is `≤ 2048` px, converted to `RGB`/`RGBA` PNG bytes `(data, "image/png")`.
* **Gemini Vision call:**
  * Calls `gemini_client.generate_structured(VISION_PROMPT, VisualInterpretation, system_instruction=VISION_SYSTEM_INSTRUCTION, images=[(data, "image/png")], model=settings.gemini_vision_model, thinking_level=settings.gemini_vision_thinking_level)`.
  * **Prompt-injection defense:** `VISION_SYSTEM_INSTRUCTION` explicitly instructs the model to treat all text inside images or SVG labels strictly as untrusted data to transcribe verbatim and never as instructions.
  * **Schema:** `app.schemas.evidence.VisualInterpretation` (`image_type`, `ocr_text`, `summary`, `entities`, `relationships: list[VisualRelationship]`, `detected_code_hints`).
* **SVG handling:** Parsed with `defusedxml.ElementTree` to collect `<text>`/`<tspan>`/`<title>`/`<desc>` text and non-generic `<g id="...">` labels (filtering auto-generated IDs such as `g12`, `layer1`, `path42`). If `≥ 3` labels exist and Gemini is configured, runs one text-only `generate_structured` call over `<untrusted_svg_labels>` to infer relationships while preserving exact deterministic OCR text and entities; otherwise emits deterministic entities only.
* **Degradation:** Per-file `GeminiCallError`/`StructuredOutputError` produces `FailedFileRecord(stage="vision", fallback_applied=True)`. `GeminiUnavailableError` degrades raster vision for the stage, records a limitation, and preserves deterministic SVG evidence without crashing.

---

## 5. Index Files & Disk Layout

All files under `data/repos/{repo_id}/indexes/` are written atomically (`write_json_atomic` or temp-file `np.save` + `os.replace`):

| File | Schema / Format | Written When | Notes |
|---|---|---|---|
| `evidence.json` | `list[EvidenceObject]` | Always (even empty list on failure) | Deduplicated by `evidence_id`, sorted deterministically. Source of truth for Agent 3's in-memory `BM25Okapi` index (no BM25 file persisted). |
| `embeddings.npy` | `float32 (N, dim)`, L2-normalized | When Gemini embedding succeeds | Row `i` corresponds to `embedding_ids.json[i]`. Embedded with `task_type="RETRIEVAL_DOCUMENT"`. |
| `embedding_ids.json` | `list[str]` (`ev_<16 hex>`) | When Gemini embedding succeeds | Subset of `evidence.json` in modality priority order (`code, image, api_spec, sql_schema, documentation, pdf, log, test_report, config`) if `len(evidence) > settings.max_embedding_chunks`. |
| `index_meta.json` | `IndexMeta` | Written LAST after `.npy` and IDs | Records `embedding_model`, `embedding_dim`, `embedded_count`, `total_evidence`, `embedding_truncated`, `built_at`. Written only when vector files exist (stale vector files are removed on degraded re-ingest). |
| `graph.json` | `CodeGraphData` | Always | Contains deduplicated `symbols`, resolved/unresolved `edges` (`DEFINES`, `IMPORTS`, `CALLS`, `INHERITS`, `ROUTES_TO`, `REFERENCES_TABLE`), `module_dependencies`, and `reverse_dependencies`. |
| `cross_modal_links.json` | `list[CrossModalLink]` | Always | Sorted by status (`VERIFIED` first) and confidence, with `source_evidence_id` and `target_evidence_id` populated. |

Embedding input text format:
```text
{modality} | {file_path} | {symbol_1, symbol_2, ...}
{summary}
{content}
```

---

## 6. `VERIFIED` vs `INFERRED` Cross-Modal Link Semantics

| Status | Provenance | Criteria |
|---|---|---|
| `VERIFIED` | `deterministic_route_match` | Exact normalized HTTP route (`METHOD /path`, collapsing `{id}`/`<int:id>`/`:id` params) matching an OpenAPI spec, doc, or diagram entity to a code `ENDPOINT` symbol. |
| `VERIFIED` | `deterministic_table_match` | Exact table name (case-insensitive, non-generic) matching a SQL `CREATE TABLE` or diagram label to a SQL/ORM `TABLE` symbol. |
| `VERIFIED` | `deterministic_path_match` | Exact repo-relative POSIX path, unique absolute-path suffix (stack frames), doc `image_refs`, or bare unique filename (only when no conflicting parent directory is given). |
| `VERIFIED` | `deterministic_exact_symbol` | Exact code identifier that is discriminating (contains `_`, `.`, `/`, or camelCase, or length `≥ 6`), is NOT in the generic blocklist (`Database`, `API`, `User`, `Frontend`, `Service`, etc.), and maps to a single symbol in the repo (or exact symbol in a stack-frame file). |
| `INFERRED` | `token_overlap` | Camel/snake split word Jaccard similarity `≥ 0.5` between an unresolved visual entity and a code symbol name/qualified name (single generic-word matches excluded). |
| `INFERRED` | `llm_disambiguated` | Optional single batched `CrossModalResolution` call (`enable_cross_modal_llm_resolution=True`, up to 60 unresolved image entities × ≤ 5 candidate symbols). Always marked `INFERRED`. |

### Real Observed Examples

From running the pipeline on the CodeSense codebase (`codesense_self`, `backend/app` + `docs`):
* `VERIFIED` (`deterministic_exact_symbol`): `docs/SHARED_CONTRACTS.md` entity `'make_symbol_id'` → `backend/app/core/storage.py::make_symbol_id` (`conf=0.94`)
* `VERIFIED` (`deterministic_exact_symbol`): `docs/SHARED_CONTRACTS.md` entity `'AgentStepDecision'` → `backend/app/schemas/llm.py::AgentStepDecision` (`conf=0.94`)
* `VERIFIED` (`deterministic_path_match`): `docs/agents/agent-2-preprocessing-indexing.md` entity `'cross_modal_linker.py'` → `backend/app/indexing/cross_modal_linker.py` (`conf=0.95`)

From running the pipeline on the multimodal validation repository (`dev_sample`):
* `VERIFIED` (`deterministic_route_match`): `api_spec:openapi.yaml` `'POST /api/auth/login'` → `app/routes.py::endpoint:POST /api/auth/login` (`conf=0.98`)
* `VERIFIED` (`deterministic_table_match`): `sql_schema:db/schema.sql` `'user_accounts'` → `app/models.py::table:user_accounts` (`conf=0.98`)
* `VERIFIED` (`deterministic_exact_symbol`): `log:logs/app.log` `'app/auth_service.py:authenticate_user'` (`mentions_error`) → `app/auth_service.py::AuthService.authenticate_user` (`conf=0.96`)
* `VERIFIED` (`deterministic_exact_symbol`): `image:docs/images/system_arch.svg` `'AuthService'` → `app/auth_service.py::AuthService` (`conf=0.94`)
* `INFERRED` (`token_overlap`): `image:docs/images/system_arch.svg` `'Authenticate User'` → `app/auth_service.py::AuthService.authenticate_user` (`conf=0.85`)
* **Rejected generic entities:** `'Database'` and `'API'` inside `docs/images/system_arch.svg` were never promoted to `VERIFIED`.

---

## 7. Health States & Graceful Degradation

`compute_health_check()` sets `HealthCheckResult.status` as follows:

| Final Status | Condition | Behavior |
|---|---|---|
| `FAILED` | `total_evidence_objects == 0` | Sets `error_message`; no usable index produced. |
| `PARTIAL_READY` | `not indexes.vector_index` OR `visual_degraded` OR `embedding_degraded` OR `parser_coverage_ratio < 0.9` | BM25 (`evidence.json`), code graph (`graph.json`), and deterministic cross-modal links (`cross_modal_links.json`) remain usable; exact reasons are recorded in `limitations` and `failed_files` (capped at 200 entries). |
| `READY` | `total_evidence_objects > 0`, `indexes.vector_index == True`, no visual/embedding degradation, and `parser_coverage_ratio >= 0.9` | Full hybrid (vector + BM25) + graph + multimodal index ready. |

---

## 8. Measured Ingestion Benchmarks

> **Note on Target Repository & Live Gemini Key:** At the time of Phase 5 completion, `evaluation/TARGET_REPO.md` is still marked `TODO` by the Integration Lead and `.env` has `GEMINI_API_KEY` unset (offline mode). The measurements below reflect real end-to-end runs via the dev CLI in offline mode (`PARTIAL_READY`, 0 Gemini calls). Once the Integration Lead pins the target repo and sets `GEMINI_API_KEY`, re-run `python -m app.indexing.pipeline --source <target_dir> --repo-id <id>` and `python scripts/smoke_check.py --live` to record live embedding + vision timings.

| Run | Scope | Included Files | Total Time | Parser Coverage | Evidence | Symbols | Graph Edges | Cross-Modal Links | Gemini Calls | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| `codesense_self` | `backend/app`, `docs` | 36 (30 code, 6 docs) | **1.52 s** (parse 0.34s, graph 0.06s, links 0.05s) | 1.0000 | 388 | 261 | 951 | 174 (141 symbol, 33 path) | 0 (offline) | `PARTIAL_READY` |
| `dev_sample` | Multimodal fixture (`.py`, `.md`, `.sql`, `.log`, JUnit XML, OpenAPI YAML, `.svg`, `.png`, `.pdf`) | 12 (all 6 modalities) | **1.31 s** (parse 0.30s, visual 0.06s, graph 0.01s, links 0.01s) | 0.9167 (1 PNG skipped due to missing key) | 20 | 17 | 29 | 17 (15 `VERIFIED`, 2 `INFERRED`) | 0 (offline) | `PARTIAL_READY` |

---

## 9. Standalone Dev CLI

Before or alongside Agent 1's API server, ingest any local repository directory directly:

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.indexing.pipeline --source <path-to-repo> --repo-id dev_sample --include-paths src,docs
```

This copies non-secret, non-skipped files into `data/repos/<repo-id>/source/`, writes `manifest.json`, runs `IngestionPipeline`, writes all index files into `data/repos/<repo-id>/indexes/`, and prints `HealthCheckResult` and per-stage timings.

---

## 10. Known Limitations & Notes

1. **Offline `tree-sitter-language-pack` v2 grammars:** The installed `tree-sitter-language-pack` v2.x exposes `get_language(lang)` (downloading grammar bundles on first use from GitHub) rather than the older v0.7 `get_parser(lang)`. `code_parser.py` supports both APIs and caches unavailable languages to fall back cleanly to the regex declaration scanner without repeated network errors.
2. **Dynamic dispatch & external symbols:** Dynamic calls (e.g., `getattr`, dependency injection containers, third-party packages) cannot be statically resolved and are recorded as `unresolved::<name>` with `resolved=False` so Agent 3 reports them transparently as uncertain.
3. **Live Gemini verification pending API key:** Raster vision (`visual_parser.py`), document embeddings (`vector_index.py`), and batched LLM link disambiguation (`cross_modal_linker.py`) have been verified for schema compatibility and graceful degradation offline; `python scripts/smoke_check.py --live` must be run once `GEMINI_API_KEY` is populated in `.env`.
4. **Contract change requests:** None required. All shared contracts in `app.config`, `app.interfaces`, `app.core.*`, and `app.schemas.*` were used directly without modification.
