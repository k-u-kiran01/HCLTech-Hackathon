"""FROZEN SHARED CONTRACT — Normalized multimodal evidence & cross-modal links."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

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


class LinkStatus(str, Enum):
    VERIFIED = "VERIFIED"
    INFERRED = "INFERRED"


class EvidenceObject(BaseModel):
    """
    Canonical normalized unit stored in `evidence.json` and indexed by FAISS & BM25.
    Produced by Agent 2; retrieved, ranked, cited, and verified by Agent 3.
    """

    evidence_id: str = Field(..., description="Stable unique ID e.g. ev_00001")
    repo_id: str
    modality: Modality
    file_path: str = Field(..., description="POSIX relative path inside repository")
    content: str = Field(..., description="Normalized textual content (code chunk, doc section, OCR+vision text, log excerpt)")
    summary: Optional[str] = Field(default=None, description="Short descriptor for display or cross-modal matching")
    start_line: Optional[int] = Field(default=None, ge=1)
    end_line: Optional[int] = Field(default=None, ge=1)
    page_number: Optional[int] = Field(default=None, ge=1)
    symbol_names: list[str] = Field(default_factory=list, description="Functions/classes/endpoints/tables covered")
    language: Optional[str] = None
    artifact_ref: Optional[str] = Field(
        default=None,
        description="POSIX relative path to original image/PDF artifact for visual inspection & UI preview",
    )
    ocr_text: Optional[str] = Field(default=None, description="Raw OCR text for image/diagram evidence")
    visual_entities: list[str] = Field(default_factory=list, description="Extracted visual entity labels")
    metadata: dict[str, Any] = Field(default_factory=dict)


class VisualRelationship(BaseModel):
    source_entity: str
    relation: str
    target_entity: str


class VisualInterpretation(BaseModel):
    """Structured output produced by Gemini Vision OCR + Diagram analysis (Partition 2)."""

    file_path: str
    image_type: str = Field(
        default="unknown",
        description="architecture_diagram | workflow_diagram | er_diagram | ui_screenshot | error_screenshot | chart | other",
    )
    ocr_text: str = ""
    summary: str = ""
    entities: list[str] = Field(default_factory=list)
    relationships: list[VisualRelationship] = Field(default_factory=list)
    detected_code_hints: list[str] = Field(
        default_factory=list,
        description="File paths, endpoints, table names, component names, or error strings spotted visually",
    )


class CrossModalLink(BaseModel):
    """Relationship connecting a visual/doc/log entity to a concrete code symbol or file."""

    link_id: str
    repo_id: str
    source_modality: Modality
    source_file_path: str
    source_entity: str
    target_modality: Modality
    target_file_path: str
    target_symbol: Optional[str] = None
    relation_type: str = Field(
        default="depicts_or_references",
        description="e.g. depicts_component, references_endpoint, matches_table, mentions_error",
    )
    status: LinkStatus = LinkStatus.INFERRED
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    provenance: str = Field(
        ...,
        description="How the link was established, e.g. deterministic_exact_symbol | deterministic_path_match | llm_disambiguated",
    )
