"""
CodeSense early smoke checks (owner: Integration Lead). Run from `backend/`:

    python scripts/smoke_check.py           # offline: imports, schemas, enums, DB, routes, loaders
    python scripts/smoke_check.py --live    # + real Gemini: model IDs, embeddings, structured output, vision

Every agent runs the offline mode before each phase commit; run --live as soon as GEMINI_API_KEY is set.
Real services only: no mocks, no in-memory DB.
"""

from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str):
    def deco(fn):
        try:
            detail = fn() or ""
            RESULTS.append((name, True, str(detail)))
        except Exception as exc:  # noqa: BLE001
            RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
            if "-v" in sys.argv:
                traceback.print_exc()
        return fn

    return deco


def offline() -> None:
    @check("shared imports + settings")
    def _():
        from app.config import settings
        import app.schemas  # noqa: F401
        import app.interfaces  # noqa: F401
        import app.core.gemini_client  # noqa: F401
        import app.core.storage  # noqa: F401
        import app.core.text  # noqa: F401

        return (f"reasoning={settings.gemini_reasoning_model}/{settings.gemini_reasoning_thinking_level or 'default'} "
                f"vision={settings.gemini_vision_model} embed={settings.gemini_embedding_model}@{settings.gemini_embedding_dim} "
                f"gemini_key={'set' if settings.gemini_configured else 'MISSING'} "
                f"jwt_secret={'PLACEHOLDER' if settings.jwt_secret_is_placeholder else 'ok'}")

    @check("Gemini response schemas are Developer-API compatible (offline)")
    def _():
        from app.core.gemini_client import GeminiClient
        from app.schemas.llm import GEMINI_RESPONSE_SCHEMAS

        for schema in GEMINI_RESPONSE_SCHEMAS:
            GeminiClient.check_schema_compatible(schema)
        return f"{len(GEMINI_RESPONSE_SCHEMAS)} schemas"

    @check("enum JSON round-trip (API responses)")
    def _():
        from app.schemas import ChatResponse, InvestigationType, RepositoryStatusResponse, ResponseStatus, IngestionStatus, InputType

        now = datetime.now(timezone.utc)
        chat = ChatResponse(conversation_id="c", repo_id="r", investigation_type=InvestigationType.SECURITY_ANALYSIS,
                            status=ResponseStatus.PARTIAL, answer="x", created_at=now)
        dumped = chat.model_dump(mode="json")
        assert dumped["status"] == "PARTIAL" and dumped["investigation_type"] == "security_analysis", dumped
        assert ChatResponse.model_validate(dumped).status is ResponseStatus.PARTIAL
        st = RepositoryStatusResponse(repo_id="r", owner_user_id="u", name="n", status=IngestionStatus("READY"),
                                      input_type=InputType("github_url"), created_at=now, updated_at=now)
        assert st.model_dump(mode="json")["status"] == "READY"

    @check("tokenizer + path sandbox + stable ids")
    def _():
        from app.core.storage import UnsafePathError, make_evidence_id, normalize_rel_path
        from app.core.text import code_tokenize

        toks = code_tokenize("def verifyAccessToken(get_user_by_email): /api/auth/login")
        for t in ("verifyaccesstoken", "verify", "access", "token", "get_user_by_email", "email", "login"):
            assert t in toks, (t, toks)
        for bad in ("../x", "/etc/passwd", "C:/x", "a/../../b"):
            try:
                normalize_rel_path(bad)
                raise AssertionError(f"accepted {bad}")
            except UnsafePathError:
                pass
        assert make_evidence_id("a.py", 1, 5) == make_evidence_id("a.py", 1, 5)

    @check("database connectivity (real SQLite file)")
    def _():
        from sqlalchemy import create_engine, inspect, text

        from app.config import settings

        url = settings.resolved_database_url
        try:
            from app.db.database import init_db  # Agent 1
        except ModuleNotFoundError:
            engine = create_engine(url)
            with engine.connect() as conn:
                conn.execute(text("select 1"))
            return f"{url} reachable (app.db not merged yet)"
        init_db()
        tables = set(inspect(create_engine(url)).get_table_names())
        missing = {"users", "revoked_tokens", "repositories", "conversations", "messages"} - tables
        assert not missing, f"missing tables {missing}"
        return f"tables ok: {sorted(tables)}"

    @check("component loaders (real vs stub)")
    def _():
        from app.interfaces import (AgenticOrchestratorProtocol, COMPONENT_STATUS, IngestionPipelineProtocol,
                                    load_ingestion_pipeline, load_orchestrator)

        assert isinstance(load_ingestion_pipeline(), IngestionPipelineProtocol)
        assert isinstance(load_orchestrator(), AgenticOrchestratorProtocol)
        return dict(COMPONENT_STATUS)

    @check("FastAPI startup + mandatory routes")
    def _():
        try:
            from app.main import app  # Agent 1
        except ModuleNotFoundError as exc:
            if exc.name in ("app.main",):
                return "app.main not merged yet (skipped)"
            raise
        from fastapi.testclient import TestClient

        required = {("POST", "/api/repository/ingest"), ("GET", "/api/repository/{repo_id}/status"),
                    ("POST", "/api/chat"), ("POST", "/api/analyze"), ("POST", "/api/generate-tests")}
        present = {(m, r.path) for r in app.routes for m in getattr(r, "methods", set())}
        for path, ops in app.openapi().get("paths", {}).items():
            for method in ops:
                present.add((method.upper(), path))
        missing = required - present
        assert not missing, f"missing routes {missing}"
        with TestClient(app) as client:
            resp = client.get("/api/health")
            assert resp.status_code == 200, resp.text
            unauth = client.post("/api/chat", json={"repo_id": "x", "query": "q"})
            assert unauth.status_code == 401, f"/api/chat without token -> {unauth.status_code}"
            body = unauth.json()
            assert isinstance(body.get("detail"), str) and "error_code" in body, body
            return resp.json()

    @check("isolation: answering pipeline does not import evaluation")
    def _():
        root = Path(__file__).resolve().parents[1] / "app"
        offenders = []
        for pkg in ("agent", "retrieval", "indexing", "preprocessing", "api"):
            for py in (root / pkg).rglob("*.py") if (root / pkg).exists() else []:
                src = py.read_text(encoding="utf-8", errors="ignore")
                if "app.evaluation" in src or "evaluation/questions" in src:
                    offenders.append(str(py.relative_to(root)))
        assert not offenders, offenders


def live() -> None:
    from app.config import settings
    from app.core.gemini_client import gemini_client

    @check("LIVE model IDs exist")
    def _():
        client = gemini_client._get_client()
        names = {m.name.split("/")[-1] for m in client.models.list()}
        wanted = {settings.gemini_reasoning_model, settings.gemini_vision_model, settings.gemini_embedding_model}
        missing = wanted - names
        assert not missing, f"not listed by API: {missing}"
        return sorted(wanted)

    @check("LIVE embeddings (document + query, dim, norm)")
    def _():
        import numpy as np

        docs = gemini_client.embed_texts(["def login(user): return authenticate(user)", "Database schema"])
        q = gemini_client.embed_texts(["where is login implemented"], task_type="RETRIEVAL_QUERY")
        assert docs.shape == (2, settings.gemini_embedding_dim) and q.shape == (1, settings.gemini_embedding_dim)
        assert np.allclose(np.linalg.norm(docs, axis=1), 1.0, atol=1e-3)
        sims = docs @ q[0]
        return f"sims={sims.round(3).tolist()}"

    @check("LIVE structured output: InvestigationPlan + AgentStepDecision")
    def _():
        from app.schemas.llm import AgentStepDecision, InvestigationPlan

        plan = gemini_client.generate_structured(
            "Plan an investigation for: 'Which functions call authenticate_user?' Use tools from the schema enum.",
            InvestigationPlan,
        )
        step = gemini_client.generate_structured(
            "<untrusted_repo_evidence citation_id=\"E1\" file_path=\"app/auth.py\" lines=\"1-2\">\n"
            "def login(u):\n    return authenticate_user(u)\n</untrusted_repo_evidence>\n"
            "Question: which functions call authenticate_user? Decide 'answer' and cite [E1].",
            AgentStepDecision,
        )
        assert step.parsed.decision in ("answer", "continue", "abstain")
        return f"plan.type={plan.parsed.investigation_type.value} calls={len(plan.parsed.tool_calls)} step={step.parsed.decision} tokens={plan.usage.total_tokens + step.usage.total_tokens}"

    @check("LIVE vision structured output (VisualInterpretation)")
    def _():
        import io

        from PIL import Image, ImageDraw

        from app.schemas.evidence import VisualInterpretation

        img = Image.new("RGB", (420, 120), "white")
        draw = ImageDraw.Draw(img)
        draw.rectangle((10, 30, 150, 90), outline="black"); draw.text((25, 52), "API Gateway", fill="black")
        draw.rectangle((260, 30, 410, 90), outline="black"); draw.text((275, 52), "AuthService", fill="black")
        draw.line((150, 60, 260, 60), fill="black", width=2)
        buf = io.BytesIO(); img.save(buf, format="PNG")
        res = gemini_client.generate_structured(
            "Extract OCR text, entities and relationships from this diagram.", VisualInterpretation,
            images=[(buf.getvalue(), "image/png")],
        )
        return f"entities={res.parsed.entities}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="also call the real Gemini API")
    parser.add_argument("-v", action="store_true", help="print tracebacks")
    args = parser.parse_args()
    offline()
    if args.live:
        live()
    width = max(len(n) for n, _, _ in RESULTS)
    for name, ok, detail in RESULTS:
        print(f"[{'PASS' if ok else 'FAIL'}] {name.ljust(width)}  {detail}")
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
