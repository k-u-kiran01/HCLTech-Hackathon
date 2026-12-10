# Target repository record (owner: Integration Lead — fill in at T+0:30, before writing questions)

| Field | Value |
|---|---|
| Repository | TODO |
| URL | TODO (https://github.com/<owner>/<repo>) |
| Licence (checked at the pinned commit) | TODO (SPDX id + link to LICENSE at that commit) |
| Branch / commit SHA | TODO / TODO |
| `include_paths` used for ingestion | TODO (keep ingestion ≤ ~1,500 files / ≤ 6,000 chunks) |
| Visual artefacts used (paths) | TODO: ≥ 2 real diagrams/screenshots referenced by ≥ 3 multimodal questions |
| Logs / test output used | TODO: real CI/test output if available, else the SYNTHETIC files in `evaluation/fixtures/overlay/logs/` (state which) |
| Why suitable | TODO (code + docs + tests + visuals that relate to specific modules) |

## Selection checklist (all must be true)
- [ ] Open-source licence that permits the intended use; we do NOT commit the upstream repository, only the URL/commit.
- [ ] Python-majority codebase (our AST parser and framework route/model extraction are strongest there).
- [ ] At least two visual artefacts that depict things that exist in code (architecture/workflow diagram, ER diagram,
      or UI/API screenshots whose labels match views, serializers, routes or models). A screenshot-only summary does not count.
- [ ] Ingestion scope (with `include_paths`) small enough to embed within the free-tier/quota budget in < 10 minutes.
- [ ] Contains tests (for test-generation and test-report questions).

Candidates from the problem statement worth checking first: Paperless-ngx (Python/Django; screenshots + documented
components), Django Oscar (Python/Django; sandbox screenshots + docs), InvenTree (Python/Django; images + docs, large —
use `include_paths`). Verify that the visual artefacts actually exist at the pinned commit before committing to one.

## Evaluation snapshot
The evaluated snapshot = upstream repo at the pinned commit + `evaluation/fixtures/overlay/` (synthetic prompt-injection
document and, if needed, synthetic logs that reference real functions). Build it as a ZIP and ingest it through
`POST /api/repository/ingest` (this also demonstrates the ZIP path); also ingest the plain GitHub URL once to demonstrate
the URL path. Record the resulting `repo_id`s in `evaluation/README.md`.
