# Agent 2 Task Guide — Multimodal Preprocessing, Knowledge Construction & Indexing

> **Role:** Multimodal Data Pipeline & Knowledge Graph Engineer  
> **Git Branch:** `agent-2/preprocessing-indexing`  
> **PlantUML Coverage:** Partition 2 (Multimodal Preprocessing) & Partition 3 (Knowledge Construction, Indexing, Cross-Modal Linking & Repository Health Check)  
> **Prerequisites:** Read `docs/SHARED_CONTRACTS.md`, `backend/app/config.py`, `backend/app/interfaces.py`, `backend/app/core/gemini_client.py`, and `backend/app/schemas/*` before writing any code.

---

## 1. Rules & Strict Boundaries

1. **Create your own branch from `main` immediately:**
   ```bash
   git checkout main
   git pull origin main
   git checkout -b agent-2/preprocessing-indexing
   ```
2. **Allowed Paths (Create/Edit ONLY inside these):**
   - `backend/app/preprocessing/` (`__init__.py`, `code_parser.py`, `doc_parser.py`, `visual_parser.py`, `log_test_parser.py`, `api_sql_parser.py`, `fallback_parser.py`, `chunker.py`)
   - `backend/app/indexing/` (`__init__.py`, `tokenizer.py`, `vector_index.py`, `bm25_index.py`, `code_graph.py`, `cross_modal_linker.py`, `evidence_store.py`, `health_check.py`, `pipeline.py`)
   - `docs/agent-2-preprocessing-indexing-docs.md`
3. **DO NOT MODIFY Frozen Shared Files or Other Agents' Paths:**
   - Do NOT edit `config.py`, `interfaces.py`, `gemini_client.py`, `schemas/*`, `main.py`, `db/`, `auth/`, `acquisition/`, `api/`, `retrieval/`, `agent/`, `evaluation/`, or `frontend/`.
4. **Gemini-Only AI Policy:**
   - Use `gemini_client` from `app.core.gemini_client` exclusively!
   - OCR + Visual interpretation -> `gemini_client.generate_with_image(...)` (`gemini-4-hydrogen`, `thinking_level=LOW`).
   - Embeddings -> `gemini_client.embed_texts(..., task_type="RETRIEVAL_DOCUMENT")` (`gemini-embedding-2`, `768` dims, L2-normalized).
   - Optional Cross-Modal Disambiguation -> `gemini_client.generate_text(...)` (guarded by `settings.enable_cross_modal_llm_resolution`).
   - Do NOT introduce local OCR binaries (Tesseract), HuggingFace models, or SentenceTransformers.
5. **No Unit Tests Initially:** Do NOT create `tests/` or `pytest` files yet. Validate each phase using a quick ad-hoc CLI/REPL smoke run against a sample folder and `python -m py_compile`.
6. **Commit & Push After Every Phase:** Follow every phase commit below.

---

## 2. Phase-by-Phase Execution Plan

### Phase 1: Deterministic Source Code, Documentation, Log, API & SQL Parsers (Partition 2A)
**Goal:** Build deterministic structured parsers for every text-based modality with accurate file paths, line numbers, page numbers, and symbol metadata.

**Files to Create:**
- `backend/app/preprocessing/__init__.py`
- `backend/app/preprocessing/code_parser.py`
  - **Python files (`.py`):** Use Python stdlib `ast` to extract exact classes, functions, async functions, methods, signatures, docstrings, start/end line numbers, imports (`import` / `from ... import`), and statically identifiable function calls (`ast.Call`).
  - **Other languages (`.js`, `.jsx`, `.ts`, `.tsx`, `.java`, `.go`, `.cpp`, `.c`, `.cs`, `.php`):** Use `tree_sitter_language_pack.get_parser(lang)` to walk CST nodes for functions, classes, methods, imports, and call expressions with 1-indexed `start_line`/`end_line`.
  - Return both extracted `SymbolEntry` list (for `CodeGraphData`) and structural code segments (for code-aware chunking).
- `backend/app/preprocessing/doc_parser.py`
  - **Markdown / Text / Config (`.md`, `.rst`, `.txt`, `.yaml`, `.yml`, `.toml`, `.ini`, `.json`):** Split Markdown cleanly by headings (`#`, `##`, `###`) while preserving exact `start_line` and `end_line`.
  - **PDFs (`.pdf`):** Use `PyMuPDF` (`import fitz`), cap at `settings.max_pdf_pages_per_file`, extract per-page text preserving `page_number` (1-indexed). Also extract embedded raster images (if non-trivial size >= 150x150 px) into `settings.repo_artifacts_dir(repo_id)` so `visual_parser.py` can analyze embedded architecture diagrams inside PDFs too!
- `backend/app/preprocessing/log_test_parser.py`
  - Parse `.log`, error `.txt`/`.json`, and JUnit/XML/HTML test reports (`defusedxml.ElementTree` for safe XML parsing).
  - Deterministically extract via regex + structured parsing: log levels (`ERROR`, `FATAL`, `EXCEPTION`, `WARNING`), exception types, stack trace frames (`file_path` + `line_number`), and failing test names/messages.
- `backend/app/preprocessing/api_sql_parser.py`
  - **OpenAPI / Swagger (`.json`, `.yaml`, `.yml`):** Extract paths, HTTP methods, operationIds, summary/descriptions, request/response schemas -> emit `SymbolEntry(kind=SymbolKind.ENDPOINT)` and rich chunk text.
  - **SQL (`.sql`):** Use `sqlparse` + regex to extract `CREATE TABLE`, columns, primary keys, `FOREIGN KEY` references -> emit `SymbolEntry(kind=SymbolKind.TABLE)` and `GraphEdge(kind=GraphEdgeKind.REFERENCES_TABLE)`.
- `backend/app/preprocessing/fallback_parser.py`
  - Encoding-safe fallback reader using `chardet` + `errors="replace"` whenever a primary parser raises an exception.
  - Always logs a `FailedFileRecord(relative_path, category, stage, reason, fallback_applied=...)` instead of crashing ingestion.

**Verification:** Run `python -m py_compile` on `backend/app/preprocessing/*.py` and smoke-parse a sample `.py`, `.md`, `.sql`, and `.log` file.

**Commit:**
```bash
git add backend/app/preprocessing
git commit -m "feat(agent-2): phase 1 - deterministic ast, tree-sitter, pdf, log, api, sql, and fallback parsers"
git push -u origin agent-2/preprocessing-indexing
```

---

### Phase 2: Multimodal Visual Parser (Gemini Vision OCR + Diagram Interpretation) & Normalization Chunker (Partition 2B)
**Goal:** Interpret images/diagrams with Gemini Vision (both OCR text extraction AND visual entity/relationship modeling) and normalize all modalities into canonical `EvidenceObject` chunks.

**Files to Create:**
- `backend/app/preprocessing/visual_parser.py`
  - Process repository images (`.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`) + extracted PDF images up to `settings.max_visual_files_per_repo` (prioritizing paths containing `arch`, `diagram`, `flow`, `erd`, `schema`, `system`, `screenshot`, `docs/`).
  - For `.svg`: extract embedded XML `<text>` tags deterministically first (using `defusedxml`) and pass SVG source/summary to Gemini text/vision for entity & relationship extraction.
  - For raster images (`.png`, `.jpg`, `.jpeg`, `.webp`): verify readability via `Pillow`, normalize large images if needed, then call `gemini_client.generate_with_image(...)` with `response_schema=VisualInterpretation` (`app.schemas.evidence.VisualInterpretation`) and `thinking_level=settings.gemini_vision_thinking_level`.
  - Prompt instructs Gemini to:
    1. Perform faithful **OCR** extracting every visible label, file path, route, table name, or error message into `ocr_text`.
    2. Classify `image_type` (`architecture_diagram`, `workflow_diagram`, `er_diagram`, `ui_screenshot`, `error_screenshot`, etc.).
    3. Extract concrete `entities`, directed `relationships`, `detected_code_hints`, and a concise technical `summary`.
  - Produce an `EvidenceObject(modality=Modality.IMAGE, artifact_ref=posix_rel_path, ocr_text=..., visual_entities=..., content=<combined OCR + structured interpretation>)`.
  - Handle Gemini API failures gracefully with `FailedFileRecord`.
- `backend/app/preprocessing/chunker.py`
  - Code-aware chunker respecting `settings.chunk_max_chars` and `settings.chunk_overlap_chars`.
  - Never splits a small/medium function or class across chunks; only splits oversized symbols on logical line boundaries while preserving accurate `start_line`, `end_line`, `file_path`, `symbol_names`, `page_number`, and `artifact_ref`.
  - Assign deterministic unique IDs `ev_00001`, `ev_00002`, ... across the entire repository.
  - Normalize all modalities into `list[EvidenceObject]`.

**Verification:** Smoke-run `visual_parser.py` on a sample diagram image (if `GEMINI_API_KEY` is configured) or verify `chunker.py` outputs valid `EvidenceObject` models.

**Commit:**
```bash
git add backend/app/preprocessing/visual_parser.py backend/app/preprocessing/chunker.py
git commit -m "feat(agent-2): phase 2 - gemini vision ocr/diagram parser and code-aware evidence chunker"
git push origin agent-2/preprocessing-indexing
```

---

### Phase 3: Hybrid Indexing — FAISS Vector Index, BM25 Index & Evidence Store (Partition 3A)
**Goal:** Persist normalized evidence objects and build both dense semantic (FAISS + `gemini-embedding-2`) and sparse lexical (code-aware BM25) indexes matching `docs/SHARED_CONTRACTS.md` Section 3.

**Files to Create:**
- `backend/app/indexing/__init__.py`
- `backend/app/indexing/tokenizer.py`
  - Export `code_tokenize(text: str) -> list[str]` splitting non-alphanumeric delimiters, `snake_case`, and `camelCase`/`PascalCase` (e.g., `verifyAccessToken` -> `["verify", "access", "token", "verifyaccesstoken"]`) lowercased.
  - Note: Agent 3 will import or replicate this exact tokenization rule!
- `backend/app/indexing/evidence_store.py`
  - Save `list[EvidenceObject]` to `settings.repo_indexes_dir(repo_id) / "evidence.json"`.
  - Provide helper `load_evidence_store(repo_id) -> dict[str, EvidenceObject]`.
- `backend/app/indexing/vector_index.py`
  - Format embeddable string per `EvidenceObject` including modality, `file_path`, `symbol_names`, and `content` (truncated safely to avoid excessive token overhead).
  - Batch embed using `gemini_client.embed_texts(texts, task_type="RETRIEVAL_DOCUMENT")` -> receives L2-normalized `float32` array of shape `(N, settings.gemini_embedding_dim)`.
  - Build `faiss.IndexFlatIP(dim)`, add vectors, save `faiss.index` and `faiss_id_map.json` (`list[str]` of `evidence_id`s) into `settings.repo_indexes_dir(repo_id)`.
- `backend/app/indexing/bm25_index.py`
  - Tokenize every `EvidenceObject` (`file_path + symbol_names + content`) using `code_tokenize`.
  - Build `rank_bm25.BM25Okapi(corpus_tokens)`.
  - Pickle `{"bm25": bm25, "evidence_ids": [obj.evidence_id for obj in objects]}` to `settings.repo_indexes_dir(repo_id) / "bm25.pkl"`.

**Verification:** Build indexes for a small mock list of `EvidenceObject`s and confirm `evidence.json`, `faiss.index`, `faiss_id_map.json`, and `bm25.pkl` exist and load cleanly.

**Commit:**
```bash
git add backend/app/indexing/tokenizer.py backend/app/indexing/evidence_store.py backend/app/indexing/vector_index.py backend/app/indexing/bm25_index.py backend/app/indexing/__init__.py
git commit -m "feat(agent-2): phase 3 - evidence store, gemini-embedding-2 faiss index, and code-aware bm25 index"
git push origin agent-2/preprocessing-indexing
```

---

### Phase 4: Code Graph, Cross-Modal Linker, Health Check & Pipeline Entrypoint (Partition 3B)
**Goal:** Construct the symbol registry + dependency/call graph, link visual entities to code/docs with provenance, run health checks, and expose `IngestionPipeline` implementing `IngestionPipelineProtocol`.

**Files to Create:**
- `backend/app/indexing/code_graph.py`
  - Aggregate all `SymbolEntry` items from `code_parser` and `api_sql_parser`.
  - Build a `networkx.DiGraph` resolving:
    - Module import edges (`IMPORTS`) resolving relative and package imports to actual repo `file_path`s where statically resolvable.
    - Function/method call edges (`CALLS`) matching symbol names across same-file and imported modules.
    - Class inheritance (`INHERITS`), definition (`DEFINES`), and SQL table references (`REFERENCES_TABLE`).
  - Compute `module_dependencies` (`file -> imported files`) AND `reverse_dependencies` (`file -> files importing it`, critical for Agent 3 Impact Analysis!).
  - Save `CodeGraphData` to `settings.repo_indexes_dir(repo_id) / "graph.json"`.
- `backend/app/indexing/cross_modal_linker.py`
  - **Step 1 (Deterministic Matching):** For every visual `EvidenceObject` (`visual_entities`, `ocr_text`, `detected_code_hints`), normalize tokens and match against:
    - Exact / case-insensitive `SymbolEntry.name` & `qualified_name` -> `status=LinkStatus.VERIFIED`, `provenance="deterministic_exact_symbol"`.
    - Exact / suffix `file_path` or API endpoint route match -> `status=LinkStatus.VERIFIED`, `provenance="deterministic_path_match"`.
    - Partial fuzzy/token overlap against code symbols or doc headings -> candidate ambiguous matches.
  - **Step 2 (Optional Gemini LLM Disambiguation):** When `settings.enable_cross_modal_llm_resolution` is `True` and ambiguous visual entities remain (with top-5 candidate symbols/files), make a batched `gemini_client.generate_text(...)` call returning verified/inferred `CrossModalLink` candidates with `status=LinkStatus.INFERRED`, `provenance="llm_disambiguated"`.
  - Save `list[CrossModalLink]` to `settings.repo_indexes_dir(repo_id) / "cross_modal_links.json"`.
- `backend/app/indexing/health_check.py`
  - Inspect parser coverage ratio (`succeeded_files / max(1, included_files)`), index files present (`faiss.index`, `bm25.pkl`, `graph.json`, `cross_modal_links.json`, `evidence.json`), and modality counts.
  - Emit `HealthCheckResult`:
    - `FAILED` if `total_evidence_objects == 0` OR both vector & BM25 indexes failed.
    - `PARTIAL_READY` if usable evidence exists AND (any non-trivial parser failure occurred OR an optional component like vector index / visual parsing partially failed); populate `limitations` and `failed_files`.
    - `READY` otherwise.
- `backend/app/indexing/pipeline.py`
  - Export `class IngestionPipeline` implementing `app.interfaces.IngestionPipelineProtocol`:
    ```python
    class IngestionPipeline:
        def run(
            self,
            manifest: RepositoryManifest,
            status_callback: Optional[StatusUpdateCallback] = None,
        ) -> HealthCheckResult:
    ```
  - Step flow:
    1. Notify `IngestionStatus.PREPROCESSING`, dispatch manifest entries to the appropriate parsers (in parallel threads for I/O/parsing or safe loop with exception isolation), normalize via `chunker`.
    2. Notify `IngestionStatus.INDEXING`, run EvidenceStore, FAISS VectorIndex, BM25Index, CodeGraph, CrossModalLinker.
    3. Run `HealthCheckResult`, write `settings.repo_status_path(repo_id)` JSON, notify final status (`READY`, `PARTIAL_READY`, or `FAILED`) via `status_callback`, and return `HealthCheckResult`.

**Verification:** Run `IngestionPipeline().run(sample_manifest)` end-to-end on a small local directory containing `.py`, `.md`, `.sql`, `.log`, and `.png`; verify all 6 files in `data/repos/{repo_id}/indexes/` and `status.json`.

**Commit:**
```bash
git add backend/app/indexing
git commit -m "feat(agent-2): phase 4 - code graph, cross-modal linker, health check, and ingestion pipeline"
git push origin agent-2/preprocessing-indexing
```

---

### Phase 5: User-Readable Preprocessing & Indexing Documentation
**Goal:** Document every parser, chunking rule, index file format, cross-modal linking heuristic, and known limitation.

**File to Create:**
- `docs/agent-2-preprocessing-indexing-docs.md` covering:
  - Supported file formats and parser architecture (Partition 2)
  - Gemini Vision OCR + Diagram interpretation prompt/schema behavior
  - Code-aware chunking & metadata preservation rules
  - Knowledge store layout (`evidence.json`, `faiss.index`, `bm25.pkl`, `graph.json`, `cross_modal_links.json`)
  - Cross-modal `VERIFIED` vs `INFERRED` provenance semantics
  - Health-check state transitions (`READY` / `PARTIAL_READY` / `FAILED`) and graceful fallback behavior

**Commit:**
```bash
git add docs/agent-2-preprocessing-indexing-docs.md
git commit -m "docs(agent-2): phase 5 - add user-readable preprocessing and indexing documentation"
git push origin agent-2/preprocessing-indexing
```

---

## 3. Integration Readiness Checklist
Before signaling ready to merge into `main`:
- [ ] `from app.indexing.pipeline import IngestionPipeline` succeeds cleanly and satisfies `isinstance(IngestionPipeline(), IngestionPipelineProtocol)`.
- [ ] All index artifacts match the exact filenames and schemas in `docs/SHARED_CONTRACTS.md` Section 3.
- [ ] Every `EvidenceObject.file_path` and `artifact_ref` is POSIX-relative (no absolute OS paths or `..`).
- [ ] All AI calls go exclusively through `app.core.gemini_client.gemini_client`.
- [ ] Zero edits to frozen shared contract files or other agents' directories.
- [ ] `python -m py_compile` passes across `backend/app/preprocessing/` and `backend/app/indexing/`.
