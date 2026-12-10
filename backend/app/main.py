"""
FastAPI application entry point for CodeSense (Agent 1).

Responsibilities:
1. Lifespan startup:
   - Initializes the SQLite database tables (`init_db()`).
   - Marks any repositories left in an in-progress ingestion state from a prior
     process crash/restart as `FAILED`.
   - Logs a warning if `JWT_SECRET_KEY` is still a placeholder value.
   - Pre-loads the ingestion pipeline and agentic orchestrator via `app.interfaces`
     so `GET /api/health` immediately reports real vs. stub status.
2. Configures CORS from `settings.cors_origin_list`.
3. Installs centralized exception handlers so EVERY non-2xx response conforms
   to the shared `ErrorResponse` JSON contract.
4. Mounts auth, repository, and RAG API routers plus `GET /api/health`.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.errors import (
    AppHTTPException,
    api_error,  # noqa: F401 — re-exported as convenience helper per Agent 1 guide
    default_error_code_for_status,
    make_error_payload,
    sanitize_validation_errors,
)
from app.api.rag import router as rag_router
from app.api.repositories import router as repositories_router
from app.auth.router import router as auth_router
from app.config import settings
from app.core.gemini_client import GeminiUnavailableError
from app.core.storage import UnsafePathError
from app.db.crud import mark_interrupted_repositories_failed
from app.db.database import SessionLocal, init_db
from app.interfaces import (
    COMPONENT_STATUS,
    load_ingestion_pipeline,
    load_orchestrator,
)
from app.schemas.rag import ErrorCode

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Run one-time startup checks and database initialization."""
    # 1. Ensure SQLite tables exist.
    init_db()

    # 2. Recover cleanly from any server restart that interrupted background ingestion.
    db = SessionLocal()
    try:
        interrupted = mark_interrupted_repositories_failed(db)
        if interrupted:
            logger.warning(
                "Marked %d interrupted repository ingestion job(s) as FAILED on startup.",
                interrupted,
            )
    finally:
        db.close()

    # 3. Warn loudly (without printing the secret) if JWT secret is not configured.
    if settings.jwt_secret_is_placeholder:
        logger.warning(
            "JWT_SECRET_KEY is using a placeholder or short value (<32 chars). "
            "Set a strong random secret in .env before deploying."
        )

    # 4. Eagerly load components through the shared interface loaders so
    #    COMPONENT_STATUS accurately shows "real" vs "stub" in /api/health.
    load_ingestion_pipeline()
    load_orchestrator()
    logger.info(
        "CodeSense API started (components=%s, gemini_configured=%s)",
        dict(COMPONENT_STATUS),
        settings.gemini_configured,
    )
    yield


app = FastAPI(
    title="CodeSense API",
    version="1.0.0",
    description="Multimodal Agentic RAG AI Software Engineering Assistant API",
    lifespan=lifespan,
)

# Configure Cross-Origin Resource Sharing so the Vite frontend can call the API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Centralized Exception Handlers (all return ErrorResponse JSON envelope)
# ---------------------------------------------------------------------------
@app.exception_handler(AppHTTPException)
async def app_http_exception_handler(_request: Request, exc: AppHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content=make_error_payload(
            detail=str(exc.detail),
            error_code=exc.error_code,
            errors=exc.errors,
        ),
    )


@app.exception_handler(StarletteHTTPException)
async def starlette_http_exception_handler(
    _request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Catch FastAPI/Starlette HTTPExceptions (e.g. 404/405) and wrap them in ErrorResponse."""
    if isinstance(exc, AppHTTPException):
        return await app_http_exception_handler(_request, exc)
    detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content=make_error_payload(
            detail=detail,
            error_code=default_error_code_for_status(exc.status_code),
        ),
    )


@app.exception_handler(HTTPException)
async def fastapi_http_exception_handler(
    request: Request, exc: HTTPException
) -> JSONResponse:
    return await starlette_http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Override FastAPI's default 422 format to match CodeSense's ErrorResponse contract."""
    return JSONResponse(
        status_code=422,
        content=make_error_payload(
            detail="Request validation failed",
            error_code=ErrorCode.VALIDATION_ERROR,
            errors=sanitize_validation_errors(exc.errors()),
        ),
    )


@app.exception_handler(GeminiUnavailableError)
async def gemini_unavailable_handler(
    _request: Request, exc: GeminiUnavailableError
) -> JSONResponse:
    """Map missing/unconfigured Gemini API key errors to HTTP 503 LLM_UNAVAILABLE."""
    return JSONResponse(
        status_code=503,
        content=make_error_payload(
            detail=str(exc),
            error_code=ErrorCode.LLM_UNAVAILABLE,
        ),
    )


@app.exception_handler(UnsafePathError)
async def unsafe_path_handler(_request: Request, exc: UnsafePathError) -> JSONResponse:
    """Map repository sandbox path escape attempts to HTTP 400 INVALID_PATH."""
    return JSONResponse(
        status_code=400,
        content=make_error_payload(
            detail=str(exc),
            error_code=ErrorCode.INVALID_PATH,
        ),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Log full traceback server-side, but return a sanitized 500 envelope to clients."""
    logger.exception("Unhandled internal server error: %s", exc)
    return JSONResponse(
        status_code=500,
        content=make_error_payload(
            detail="An internal server error occurred.",
            error_code=ErrorCode.INTERNAL_ERROR,
        ),
    )


# ---------------------------------------------------------------------------
# Health Check Endpoint & Routers
# ---------------------------------------------------------------------------
def _mount_router(application: FastAPI, router) -> None:
    """
    Register each `APIRoute` from `router` directly onto `application`.

    Why not `application.include_router(router)`?
    FastAPI >= 0.166 stores included routers as `_IncludedRouter` wrappers inside
    `app.routes` rather than flat `APIRoute` instances, which breaks route-list
    inspectors that read `r.path` / `r.methods` directly (such as
    `scripts/smoke_check.py`). Registering routes via the public `add_api_route`
    API keeps routers cleanly modular while exposing flat `APIRoute` entries in
    `app.routes` and identical OpenAPI documentation on every FastAPI version.
    """
    for route in router.routes:
        application.add_api_route(
            path=route.path,
            endpoint=route.endpoint,
            response_model=route.response_model,
            status_code=route.status_code,
            tags=list(route.tags),
            dependencies=list(route.dependencies),
            summary=route.summary,
            description=route.description,
            response_description=route.response_description,
            responses=route.responses,
            deprecated=route.deprecated,
            methods=list(route.methods),
            operation_id=route.operation_id,
            include_in_schema=route.include_in_schema,
            name=route.name,
        )


_mount_router(app, auth_router)
_mount_router(app, repositories_router)
_mount_router(app, rag_router)


@app.get("/api/health", tags=["System"])
def health_check() -> dict:
    """Public health check reporting active real-vs-stub backend components."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "components": dict(COMPONENT_STATUS),
        "gemini_configured": settings.gemini_configured,
    }
