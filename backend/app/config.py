"""
FROZEN SHARED CONTRACT — DO NOT MODIFY ON FEATURE BRANCHES WITHOUT COORDINATOR APPROVAL.

Centralized typed configuration loaded from the project root `.env` file.
All 4 agents MUST import `settings` from `app.config` rather than reading
environment variables ad hoc.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repository root so `.env` works whether launched from root or `backend/`
_THIS_FILE = Path(__file__).resolve()
_BACKEND_DIR = _THIS_FILE.parent.parent
_PROJECT_ROOT = _BACKEND_DIR.parent

ThinkingLevel = Literal["LOW", "MEDIUM", "HIGH", "XHIGH"]


class Settings(BaseSettings):
    """Application settings bound to `.env`."""

    model_config = SettingsConfigDict(
        env_file=(str(_PROJECT_ROOT / ".env"), str(_BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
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

    # 3. Gemini-Only AI Model Stack
    gemini_api_key: str = ""
    gemini_reasoning_model: str = "gemini-4-hydrogen"
    gemini_reasoning_thinking_level: ThinkingLevel = "MEDIUM"
    gemini_vision_model: str = "gemini-4-hydrogen"
    gemini_vision_thinking_level: ThinkingLevel = "LOW"
    gemini_embedding_model: str = "gemini-embedding-2"
    gemini_embedding_dim: int = Field(default=768, ge=128, le=3072)
    gemini_embedding_batch_size: int = Field(default=32, ge=1, le=128)
    enable_llm_reranker: bool = False
    gemini_reranker_model: str = "gemini-4-hydrogen"
    gemini_reranker_thinking_level: ThinkingLevel = "LOW"
    gemini_eval_judge_model: str = "gemini-4-hydrogen"
    gemini_eval_judge_thinking_level: ThinkingLevel = "MEDIUM"
    enable_cross_modal_llm_resolution: bool = True

    # 4. Storage & Database
    data_dir: str = "./data"
    database_url: str = "sqlite+aiosqlite:///./data/codesense.db"

    # 5. Repository Acquisition & Safety Limits
    max_zip_upload_mb: int = 100
    max_extracted_size_mb: int = 300
    max_extracted_files: int = 5000
    max_file_size_mb: int = 5
    git_clone_timeout_seconds: int = 120

    # 6. Preprocessing & Chunking Budgets
    chunk_max_chars: int = 2400
    chunk_overlap_chars: int = 250
    max_visual_files_per_repo: int = 40
    max_pdf_pages_per_file: int = 100

    # 7. Agentic Retrieval & Reasoning Budgets
    agent_max_iterations: int = 4
    agent_max_tool_calls: int = 16
    agent_max_evidence_tokens: int = 24000
    agent_timeout_seconds: int = 90
    agent_tool_retry_limit: int = 2
    retrieval_top_k_vector: int = 12
    retrieval_top_k_bm25: int = 12
    retrieval_rrf_k: int = 60
    retrieval_final_top_k: int = 12

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_data_dir(self) -> Path:
        raw = Path(self.data_dir)
        if raw.is_absolute():
            return raw
        return (_PROJECT_ROOT / raw).resolve()

    @property
    def resolved_database_url(self) -> str:
        """Resolve relative SQLite URL against project root for consistent CWD behavior."""
        prefix = "sqlite+aiosqlite:///./"
        if self.database_url.startswith(prefix):
            rel = self.database_url[len(prefix) :]
            abs_db = (_PROJECT_ROOT / rel).resolve()
            return f"sqlite+aiosqlite:///{abs_db.as_posix()}"
        return self.database_url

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

    def repo_status_path(self, repo_id: str) -> Path:
        return self.repo_dir(repo_id) / "status.json"


settings = Settings()
