"""
SHARED CONTRACT (owner: Integration Lead) — do not edit on feature branches.

Centralized typed configuration loaded from the project root `.env` file.
All agents MUST import `settings` from `app.config` rather than reading
environment variables ad hoc. Every new variable needs a safe default so the
app boots without a `.env` (only Gemini calls require GEMINI_API_KEY).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

# Resolve repository root so `.env` works whether launched from root or `backend/`
_THIS_FILE = Path(__file__).resolve()
_BACKEND_DIR = _THIS_FILE.parent.parent
_PROJECT_ROOT = _BACKEND_DIR.parent

# Values accepted by google-genai 3.x `types.ThinkingConfig(thinking_level=...)`.
# Empty string = do not send a thinking config (for models that reject it).
VALID_THINKING_LEVELS = {"", "MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH"}
ThinkingLevel = str

PLACEHOLDER_PREFIX = "REPLACE_WITH"


class Settings(BaseSettings):
    """Application settings bound to `.env`."""

    model_config = SettingsConfigDict(
        env_file=(str(_PROJECT_ROOT / ".env"), str(_BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """
        Let explicit non-placeholder values in project `.env` override stale Windows/OS
        environment variables, while still falling back to OS env vars whenever `.env`
        is missing or still contains a `REPLACE_WITH...` placeholder (CI / Docker friendly).
        """
        class _NonPlaceholderDotEnv(PydanticBaseSettingsSource):
            def __init__(self, inner: PydanticBaseSettingsSource) -> None:
                super().__init__(settings_cls)
                self._inner = inner

            def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
                return self._inner.get_field_value(field, field_name)

            def __call__(self) -> dict[str, Any]:
                raw = self._inner()
                return {
                    k: v
                    for k, v in raw.items()
                    if not (isinstance(v, str) and v.strip().startswith(PLACEHOLDER_PREFIX))
                }

        return (
            init_settings,
            _NonPlaceholderDotEnv(dotenv_settings),
            env_settings,
            file_secret_settings,
        )

    # 1. Application & Server
    app_name: str = "CodeSense"
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # 2. Authentication & Security
    jwt_secret_key: str = "REPLACE_WITH_STRONG_RANDOM_SECRET_AT_LEAST_32_CHARS"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480

    # 3. Gemini model stack (IDs are NOT assumed valid: verify with
    #    `python scripts/smoke_check.py --live` once GEMINI_API_KEY is set).
    gemini_api_key: str = ""
    gemini_reasoning_model: str = "gemini-4-hydrogen"
    gemini_reasoning_thinking_level: ThinkingLevel = "MEDIUM"
    gemini_vision_model: str = "gemini-4-hydrogen"
    gemini_vision_thinking_level: ThinkingLevel = "LOW"
    gemini_verifier_thinking_level: ThinkingLevel = "LOW"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_embedding_dim: int = Field(default=768, ge=128, le=3072)
    gemini_embedding_batch_size: int = Field(default=32, ge=1, le=100)
    gemini_embedding_use_task_type: bool = True
    gemini_request_timeout_seconds: int = Field(default=60, ge=5, le=600)
    gemini_max_retries: int = Field(default=2, ge=0, le=5)
    gemini_fallback_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_thinking_level: ThinkingLevel = "LOW"
    enable_llm_reranker: bool = False
    gemini_reranker_model: str = "gemini-4-hydrogen"
    gemini_reranker_thinking_level: ThinkingLevel = "LOW"
    gemini_eval_judge_model: str = "gemini-4-hydrogen"
    gemini_eval_judge_thinking_level: ThinkingLevel = "MEDIUM"
    enable_cross_modal_llm_resolution: bool = True
    enable_llm_verifier: bool = True

    # 4. Storage & Database (synchronous SQLAlchemy + stdlib sqlite3)
    data_dir: str = "./data"
    database_url: str = "sqlite:///./data/codesense.db"

    # 5. Repository Acquisition & Safety Limits
    max_zip_upload_mb: int = 100
    max_extracted_size_mb: int = 300
    max_extracted_files: int = 5000
    max_file_size_mb: int = 5
    git_clone_timeout_seconds: int = 120

    # 6. Preprocessing, Chunking & Ingestion Cost Budgets
    chunk_max_chars: int = 2400
    chunk_overlap_chars: int = 250
    max_visual_files_per_repo: int = 40
    max_pdf_pages_per_file: int = 100
    max_embedding_chunks: int = 6000
    ingestion_worker_threads: int = 4

    # 7. Agentic Retrieval & Reasoning Budgets
    agent_max_iterations: int = 3
    agent_max_tool_calls: int = 12
    agent_max_visual_calls: int = 2
    agent_max_evidence_tokens: int = 24000
    agent_timeout_seconds: int = 120
    agent_tool_retry_limit: int = 1
    agent_history_turns: int = 6
    retrieval_top_k_vector: int = 12
    retrieval_top_k_bm25: int = 12
    retrieval_rrf_k: int = 60
    retrieval_final_top_k: int = 12

    @field_validator(
        "gemini_reasoning_thinking_level",
        "gemini_vision_thinking_level",
        "gemini_verifier_thinking_level",
        "gemini_fallback_thinking_level",
        "gemini_reranker_thinking_level",
        "gemini_eval_judge_thinking_level",
        mode="before",
    )
    @classmethod
    def _normalize_thinking_level(cls, value: object) -> str:
        level = str(value or "").strip().upper()
        if level in {"NONE", "OFF"}:
            level = ""
        if level not in VALID_THINKING_LEVELS:
            raise ValueError(f"thinking level must be one of {sorted(VALID_THINKING_LEVELS)}, got {value!r}")
        return level

    # ------------------------------------------------------------------ helpers
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def gemini_configured(self) -> bool:
        key = self.gemini_api_key.strip()
        return bool(key) and not key.startswith(PLACEHOLDER_PREFIX)

    @property
    def jwt_secret_is_placeholder(self) -> bool:
        return self.jwt_secret_key.startswith(PLACEHOLDER_PREFIX) or len(self.jwt_secret_key) < 32

    @property
    def resolved_data_dir(self) -> Path:
        raw = Path(self.data_dir)
        if raw.is_absolute():
            return raw
        return (_PROJECT_ROOT / raw).resolve()

    @property
    def resolved_database_url(self) -> str:
        """
        Synchronous SQLite URL resolved against the project root.
        Legacy `sqlite+aiosqlite://` values are normalized to the sync driver so an
        older `.env` keeps working.
        """
        url = self.database_url.replace("sqlite+aiosqlite://", "sqlite://", 1)
        prefix = "sqlite:///./"
        if url.startswith(prefix):
            abs_db = (_PROJECT_ROOT / url[len(prefix):]).resolve()
            abs_db.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{abs_db.as_posix()}"
        return url

    # Canonical per-repository disk layout (see docs/SHARED_CONTRACTS.md §3)
    def repo_dir(self, repo_id: str) -> Path:
        return self.resolved_data_dir / "repos" / repo_id

    def repo_source_dir(self, repo_id: str) -> Path:
        return self.repo_dir(repo_id) / "source"

    def repo_indexes_dir(self, repo_id: str) -> Path:
        return self.repo_dir(repo_id) / "indexes"

    def repo_artifacts_dir(self, repo_id: str) -> Path:
        return self.repo_dir(repo_id) / "artifacts"

    def repo_manifest_path(self, repo_id: str) -> Path:
        return self.repo_dir(repo_id) / "manifest.json"

    def repo_index_file(self, repo_id: str, name: str) -> Path:
        """Path of a canonical index file (names in app.core.storage.INDEX_FILES)."""
        return self.repo_indexes_dir(repo_id) / name


settings = Settings()
