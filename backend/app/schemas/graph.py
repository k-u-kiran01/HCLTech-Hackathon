"""SHARED CONTRACT (owner: Integration Lead) — Symbol registry, dependency graph, and call graph."""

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
    symbol_id: str = Field(..., description="app.core.storage.make_symbol_id(file_path, qualified_name)")
    name: str
    qualified_name: str = Field(..., description="Class.method or function name; module symbols use the dotted module path")
    kind: SymbolKind
    file_path: str
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    language: Optional[str] = None
    signature: Optional[str] = None
    docstring: Optional[str] = None
    route: Optional[str] = Field(default=None, description="HTTP method + path for ENDPOINT symbols, e.g. 'POST /api/login'")
    imports: list[str] = Field(default_factory=list)
    calls: list[str] = Field(default_factory=list, description="Raw callee names as written in source")


class GraphEdgeKind(str, Enum):
    IMPORTS = "imports"
    CALLS = "calls"
    INHERITS = "inherits"
    DEFINES = "defines"
    ROUTES_TO = "routes_to"
    REFERENCES_TABLE = "references_table"


class GraphEdge(BaseModel):
    """
    Node IDs are SymbolEntry.symbol_id or, for module-level nodes, the POSIX file path.
    Unresolvable targets (dynamic dispatch, framework magic, external libs) use `unresolved::<raw name>`
    with resolved=False — the agent must present these as uncertain.
    """

    source_id: str
    target_id: str
    kind: GraphEdgeKind
    source_file: str
    target_file: Optional[str] = None
    line_number: Optional[int] = None
    resolved: bool = True


class CodeGraphData(BaseModel):
    """Serialized into `indexes/graph.json` by Agent 2 and loaded into a networkx.DiGraph by Agent 3."""

    repo_id: str
    symbols: list[SymbolEntry] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    module_dependencies: dict[str, list[str]] = Field(
        default_factory=dict, description="file_path -> repo file_paths it imports (resolved only)"
    )
    reverse_dependencies: dict[str, list[str]] = Field(
        default_factory=dict, description="file_path -> repo file_paths that import it (impact analysis)"
    )
