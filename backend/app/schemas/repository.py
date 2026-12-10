"""SHARED CONTRACT (owner: Integration Lead) — Repository acquisition, manifest & ingestion status schemas.

Enums are `str` Enums: persist `.value` in SQLite String columns and rebuild with `IngestionStatus(value)`.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class InputType(str, Enum):
    GITHUB_URL = "github_url"
    ZIP_UPLOAD = "zip_upload"


class IngestionStatus(str, Enum):
    QUEUED = "QUEUED"
    ACQUIRING = "ACQUIRING"
    PREPROCESSING = "PREPROCESSING"
    INDEXING = "INDEXING"
    READY = "READY"
    PARTIAL_READY = "PARTIAL_READY"
    FAILED = "FAILED"


class FileCategory(str, Enum):
    SOURCE_CODE = "source_code"
    DOCUMENTATION = "documentation"
    PDF = "pdf"
    IMAGE = "image"
    API_SPEC = "api_spec"
    SQL_SCHEMA = "sql_schema"
    LOG = "log"
    TEST_REPORT = "test_report"
    CONFIG = "config"
    UNSUPPORTED = "unsupported"


class FileManifestEntry(BaseModel):
    """Single discovered file inside an acquired repository."""

    relative_path: str = Field(..., description="POSIX-style path relative to repo source root")
    category: FileCategory
    language: Optional[str] = Field(default=None, description="Detected language e.g. python, typescript")
    size_bytes: int = Field(..., ge=0)
    sha256: str = Field(..., description="Content hash for provenance & deduplication")
    extension: str = Field(default="")


class RepositoryManifest(BaseModel):
    """Produced by Agent 1 (Partition 1) and consumed by Agent 2 (Partition 2 & 3)."""

    repo_id: str
    owner_user_id: str
    name: str
    input_type: InputType
    source_url: Optional[str] = None
    branch: Optional[str] = None
    commit_sha: Optional[str] = None
    license_name: Optional[str] = None
    include_paths: list[str] = Field(
        default_factory=list, description="Optional POSIX path prefixes limiting ingestion scope (large repos)"
    )
    created_at: datetime
    total_files_discovered: int = 0
    total_files_included: int = 0
    filtered_out_count: int = 0
    category_counts: dict[str, int] = Field(default_factory=dict)
    files: list[FileManifestEntry] = Field(default_factory=list)


class FailedFileRecord(BaseModel):
    relative_path: str
    category: FileCategory = FileCategory.UNSUPPORTED
    stage: str = Field(..., description="e.g. parsing, ocr, vision, embedding")
    reason: str
    fallback_applied: bool = False


class ModalityAvailability(BaseModel):
    code: bool = False
    docs: bool = False
    pdfs: bool = False
    images: bool = False
    logs_and_tests: bool = False
    api_and_sql: bool = False


class IndexReadiness(BaseModel):
    vector_index: bool = False  # embeddings.npy + embedding_ids.json + index_meta.json written
    bm25_index: bool = False    # evidence.json non-empty (BM25 is rebuilt in memory by Agent 3 at load time)
    code_graph: bool = False
    cross_modal_links: bool = False
    evidence_store: bool = False


class HealthCheckResult(BaseModel):
    """Produced by Agent 2 (Partition 3 Health Check)."""

    status: IngestionStatus = Field(..., description="Final pipeline status: READY | PARTIAL_READY | FAILED")
    parser_coverage_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    total_evidence_objects: int = 0
    total_symbols: int = 0
    total_graph_edges: int = 0
    total_cross_modal_links: int = 0
    modalities: ModalityAvailability = Field(default_factory=ModalityAvailability)
    indexes: IndexReadiness = Field(default_factory=IndexReadiness)
    limitations: list[str] = Field(default_factory=list)
    failed_files: list[FailedFileRecord] = Field(default_factory=list)
    error_message: Optional[str] = None


class IndexMeta(BaseModel):
    """Written to indexes/index_meta.json by Agent 2; Agent 3 refuses vector search on model/dim mismatch."""

    repo_id: str
    embedding_model: str
    embedding_dim: int
    embedded_count: int = 0
    total_evidence: int = 0
    embedding_truncated: bool = False
    built_at: datetime


class RepoContext(BaseModel):
    """Typed repository metadata passed by Agent 1 to the orchestrator (replaces untyped dicts)."""

    repo_id: str
    owner_user_id: str
    name: str
    status: IngestionStatus
    source_url: Optional[str] = None
    branch: Optional[str] = None
    commit_sha: Optional[str] = None
    license_name: Optional[str] = None
    category_counts: dict[str, int] = Field(default_factory=dict)
    modalities: ModalityAvailability = Field(default_factory=ModalityAvailability)
    limitations: list[str] = Field(default_factory=list)


class RepositoryIngestResponse(BaseModel):
    repo_id: str
    name: str
    status: IngestionStatus
    input_type: InputType
    source_url: Optional[str] = None
    branch: Optional[str] = None
    commit_sha: Optional[str] = None
    license_name: Optional[str] = None
    message: str


class RepositoryStatusResponse(BaseModel):
    repo_id: str
    owner_user_id: str
    name: str
    status: IngestionStatus
    input_type: InputType
    source_url: Optional[str] = None
    branch: Optional[str] = None
    commit_sha: Optional[str] = None
    license_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    total_files: int = 0
    category_counts: dict[str, int] = Field(default_factory=dict)
    health: Optional[HealthCheckResult] = None
    error_message: Optional[str] = None


class RepositoryListResponse(BaseModel):
    """List endpoints ALWAYS return a wrapper object, never a raw JSON array, and are not paginated."""

    repositories: list[RepositoryStatusResponse] = Field(default_factory=list)
