"""FROZEN SHARED CONTRACT — Symbol registry, dependency graph, and call graph."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class SymbolKind(str, Enum):
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    ENDPOINT = "endpoint"
    TABLE = "table"
    COMPONENT = "component"


class SymbolEntry(BaseModel):
    symbol_id: str = Field(..., description="Unique symbol key, e.g. backend/auth.py::verify_token")
    name: str
    qualified_name: str
    kind: SymbolKind
    file_path: str
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    language: Optional[str] = None
    signature: Optional[str] = None
    docstring: Optional[str] = None
    imports: list[str] = Field(default_factory=list)
    calls: list[str] = Field(default_factory=list)


class GraphEdgeKind(str, Enum):
    IMPORTS = "imports"
    CALLS = "calls"
    INHERITS = "inherits"
    DEFINES = "defines"
    ROUTES_TO = "routes_to"
    REFERENCES_TABLE = "references_table"


class GraphEdge(BaseModel):
    source_id: str
    target_id: str
    kind: GraphEdgeKind
    source_file: str
    target_file: Optional[str] = None
    line_number: Optional[int] = None
    resolved: bool = True


class CodeGraphData(BaseModel):
    """Serialized into `data/repos/{repo_id}/indexes/graph.json` by Agent 2 and loaded by Agent 3."""

    repo_id: str
    symbols: list[SymbolEntry] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    module_dependencies: dict[str, list[str]] = Field(
        default_factory=dict,
        description="file_path -> list of imported file_paths/modules",
    )
    reverse_dependencies: dict[str, list[str]] = Field(
        default_factory=dict,
        description="file_path -> list of file_paths that depend on it (for Impact Analysis)",
    )
