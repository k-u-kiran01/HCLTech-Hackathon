"""SHARED CONTRACT (owner: Integration Lead) — Normalized multimodal evidence & cross-modal links."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class Modality(str, Enum):
    CODE = "code"
    DOCUMENTATION = "documentation"
    PDF = "pdf"
    IMAGE = "image"
    LOG = "log"
    TEST_REPORT = "test_report"
    API_SPEC = "api_spec"
    SQL_SCHEMA = "sql_schema"
    CONFIG = "config"
    FINDING = "finding"  # synthetic evidence produced by read-only tools (security scan, visual inspection)


class LinkStatus(str, Enum):
    # VERIFIED: deterministic match on a discriminating identifier: exact file path, exact API route,
    #           exact SQL table name, or an exact code identifier that is unique in the symbol table
    #           (contains `_`, `.`, `/`, or camelCase, or is >= 6 chars and maps to one symbol).
    # INFERRED: fuzzy/token overlap, generic words ("Database", "API"), or LLM disambiguation.
    #           Must be presented as "possible match" in answers.
    VERIFIED = "VERIFIED"
    INFERRED = "INFERRED"


class EvidenceObject(BaseModel):
    """
    Canonical normalized unit stored in `indexes/evidence.json`, embedded and BM25-indexed.
    Produced by Agent 2; retrieved, ranked, cited and verified by Agent 3.
    Every chunk ALWAYS carries its provenance (file, lines/page, artefact).
    """

    evidence_id: str = Field(..., description="Stable ID from app.core.storage.make_evidence_id (ev_<16 hex>)")
    repo_id: str
    modality: Modality
    file_path: str = Field(..., description="POSIX path relative to repo source root")
    content: str = Field(..., description="Normalized text (code chunk, doc section, OCR+vision text, log excerpt)")
    summary: Optional[str] = Field(default=None, description="Short descriptor for display/cross-modal matching")
    start_line: Optional[int] = Field(default=None, ge=1)
    end_line: Optional[int] = Field(default=None, ge=1)
    page_number: Optional[int] = Field(default=None, ge=1)
    symbol_names: list[str] = Field(default_factory=list, description="Function/class/endpoint/table names covered")
    symbol_ids: list[str] = Field(default_factory=list, description="SymbolEntry.symbol_id values defined in this chunk")
    language: Optional[str] = None
    artifact_ref: Optional[str] = Field(
        default=None, description="POSIX relative path of the original image/PDF for visual inspection & UI preview"
    )
    artifact_root: Literal["source", "artifacts"] = Field(
        default="source", description="Directory artifact_ref is relative to: repo source/ or derived artifacts/"
    )
    ocr_text: Optional[str] = Field(default=None, description="Raw OCR text for image/diagram evidence")
    visual_entities: list[str] = Field(default_factory=list, description="Extracted visual entity labels")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Free-form; NEVER sent as an LLM response schema")


class VisualRelationship(BaseModel):
    source_entity: str
    relation: str
    target_entity: str


class VisualInterpretation(BaseModel):
    """
    Gemini Vision structured output (Partition 2). Flat & Gemini-schema compatible
    (checked offline by scripts/smoke_check.py). `file_path` is filled in by the caller, not the model.
    """

    file_path: str = ""
    image_type: str = Field(
        default="other",
        description="architecture_diagram | workflow_diagram | er_diagram | ui_screenshot | error_screenshot | chart | logo_or_decorative | other",
    )
    ocr_text: str = Field(default="", description="All visible text, verbatim")
    summary: str = ""
    entities: list[str] = Field(default_factory=list)
    relationships: list[VisualRelationship] = Field(default_factory=list)
    detected_code_hints: list[str] = Field(
        default_factory=list,
        description="File paths, endpoints, table names, class/component names, or error strings visible in the image",
    )


class CrossModalLink(BaseModel):
    """Relationship connecting a visual/doc/log/spec entity to a concrete code symbol or file."""

    link_id: str = Field(..., description="app.core.storage.make_link_id(...)")
    repo_id: str
    source_modality: Modality
    source_file_path: str
    source_evidence_id: Optional[str] = None
    source_entity: str
    target_modality: Modality
    target_file_path: str
    target_evidence_id: Optional[str] = None
    target_symbol: Optional[str] = Field(default=None, description="SymbolEntry.symbol_id when resolved")
    relation_type: str = Field(
        default="depicts_or_references",
        description="depicts_component | references_endpoint | matches_table | mentions_error | mentions_path",
    )
    status: LinkStatus = LinkStatus.INFERRED
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    provenance: str = Field(
        ...,
        description="deterministic_exact_symbol | deterministic_path_match | deterministic_route_match | deterministic_table_match | token_overlap | llm_disambiguated",
    )
