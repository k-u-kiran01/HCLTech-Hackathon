"""
Unified API error helpers and JSON-safe validation error formatting (Agent 1).

Contract §5.4 requires EVERY non-2xx HTTP response to follow `ErrorResponse`:
    {"detail": "<string>", "error_code": "<ErrorCode>", "errors": [...]?}

By raising `api_error(...)` everywhere in Agent 1's code (auth, acquisition,
dependencies, endpoints), FastAPI's centralized exception handler in `main.py`
guarantees that clients always receive this exact envelope.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException

from app.schemas.rag import ErrorCode, ErrorResponse


class AppHTTPException(HTTPException):
    """HTTPException carrying a machine-readable CodeSense `ErrorCode`."""

    def __init__(
        self,
        status_code: int,
        error_code: ErrorCode,
        detail: str,
        errors: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.error_code = error_code
        self.errors = errors


def api_error(
    status_code: int,
    error_code: ErrorCode,
    detail: str,
    errors: Optional[list[dict[str, Any]]] = None,
) -> AppHTTPException:
    """Factory helper to build a structured API error ready to be raised."""
    return AppHTTPException(
        status_code=status_code,
        error_code=error_code,
        detail=detail,
        errors=errors,
    )


def make_error_payload(
    detail: str,
    error_code: ErrorCode,
    errors: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Build a JSON-serializable dict matching `ErrorResponse`."""
    payload = ErrorResponse(detail=detail, error_code=error_code, errors=errors)
    return payload.model_dump(mode="json", exclude_none=True)


def sanitize_validation_errors(raw_errors: Any) -> list[dict[str, Any]]:
    """
    Convert FastAPI / Pydantic v2 `exc.errors()` into strictly JSON-safe dicts.

    Pydantic v2 sometimes includes raw Python exception objects (e.g. ValueError
    inside `ctx["error"]`) or bytes inside `input`, which crash standard JSON
    encoders if returned verbatim. We recursively normalize unsupported values
    to strings so HTTP 422 responses never turn into HTTP 500s.
    """

    def _clean(value: Any) -> Any:
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        if isinstance(value, dict):
            return {str(k): _clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_clean(item) for item in value]
        return str(value)

    cleaned = _clean(raw_errors)
    if isinstance(cleaned, list):
        return [item if isinstance(item, dict) else {"message": str(item)} for item in cleaned]
    return [{"message": str(cleaned)}]


def default_error_code_for_status(status_code: int) -> ErrorCode:
    """Map standard HTTP status codes from FastAPI/Starlette to an `ErrorCode`."""
    mapping = {
        400: ErrorCode.VALIDATION_ERROR,
        401: ErrorCode.AUTH_INVALID_CREDENTIALS,
        403: ErrorCode.FORBIDDEN_REPO_ACCESS,
        404: ErrorCode.NOT_FOUND,
        409: ErrorCode.REPO_NOT_READY,
        413: ErrorCode.PAYLOAD_TOO_LARGE,
        422: ErrorCode.VALIDATION_ERROR,
        503: ErrorCode.LLM_UNAVAILABLE,
    }
    return mapping.get(status_code, ErrorCode.INTERNAL_ERROR)
