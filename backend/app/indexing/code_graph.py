"""
Agent 2 — Code Graph constructor (Partition 3).

Builds `CodeGraphData` and persists it atomically to `indexes/graph.json`:
  - Nodes: symbol IDs (`file::qualified_name`) and module POSIX file paths.
  - Edges:
      * DEFINES          (module -> symbol, class -> model table)
      * IMPORTS          (module -> resolved repo module file path)
      * CALLS            (caller symbol -> callee symbol; resolution order: same file ->
                          imported modules -> unique repo-wide name -> `unresolved::<name>`)
      * INHERITS         (class -> resolved base class or `unresolved::<base>`)
      * ROUTES_TO        (endpoint -> handler symbol or `unresolved::<handler>`)
      * REFERENCES_TABLE (table -> resolved target table or `unresolved::table:<name>`)
  - Populates `module_dependencies` and `reverse_dependencies` (resolved repo files only).
"""

from __future__ import annotations

import posixpath
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Optional

from app.config import settings
from app.core.storage import GRAPH_FILE, write_json_atomic
from app.schemas.graph import CodeGraphData, GraphEdge, GraphEdgeKind, SymbolEntry, SymbolKind

_BUILTIN_CALLS = frozenset({
    "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple", "bytes",
    "print", "range", "enumerate", "zip", "sorted", "reversed", "min", "max", "sum",
    "any", "all", "map", "filter", "abs", "round", "isinstance", "issubclass", "type",
    "id", "hash", "repr", "ord", "chr", "open", "super", "hasattr", "getattr", "setattr",
    "delattr", "vars", "dir", "callable", "iter", "next", "format", "object",
    "Exception", "ValueError", "TypeError", "KeyError", "AttributeError", "RuntimeError",
    "IndexError", "NotImplementedError", "FileNotFoundError", "OSError", "AssertionError",
    "append", "extend", "insert", "pop", "remove", "clear", "copy", "update", "get",
    "items", "keys", "values", "setdefault", "add", "discard", "join", "split", "rsplit",
    "splitlines", "strip", "lstrip", "rstrip", "lower", "upper", "replace", "startswith",
    "endswith", "find", "count", "encode", "decode", "read", "write", "close",
    "console.log", "console.error", "console.warn", "JSON.stringify", "JSON.parse",
    "Object.keys", "Object.values", "Object.entries", "Array.isArray", "Promise.all",
})

_JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs")


def _build_file_lookup(repo_files: set[str]) -> tuple[dict[str, str], dict[str, list[str]]]:
    """
    Build module-path -> file-path indices:
      - `exact_dotted`: dotted path from repo root (e.g. `app.auth` -> `app/auth.py`,
        `backend.app.auth` -> `backend/app/auth.py`)
      - `suffix_dotted`: stripped leading root dirs (e.g. `app.auth` -> [`backend/app/auth.py`])
    """
    exact_dotted: dict[str, str] = {}
    suffix_dotted: dict[str, list[str]] = defaultdict(list)

    for rel in sorted(repo_files):
        p = PurePosixPath(rel)
        if p.suffix.lower() != ".py":
            continue
        parts = list(p.parts)
        stem = PurePosixPath(parts[-1]).stem
        if stem == "__init__":
            mod_parts = parts[:-1]
        else:
            mod_parts = parts[:-1] + [stem]
        if not mod_parts:
            continue

        full_mod = ".".join(mod_parts)
        exact_dotted.setdefault(full_mod, rel)

        # Also index sub-suffixes after common source roots (e.g., src/, backend/, lib/)
        for i in range(1, len(mod_parts)):
            sub = ".".join(mod_parts[i:])
            if rel not in suffix_dotted[sub]:
                suffix_dotted[sub].append(rel)

    return exact_dotted, suffix_dotted


def _resolve_import_to_file(
    source_file: str,
    raw_import: str,
    repo_files: set[str],
    exact_dotted: dict[str, str],
    suffix_dotted: dict[str, list[str]],
) -> Optional[str]:
    """Resolve an import string (Python dotted/relative or JS/TS relative) to a repo file path."""
    imp = (raw_import or "").strip()
    if not imp:
        return None

    source_dir = posixpath.dirname(source_file)

    # 1. JS / TS / C relative path imports (`./foo`, `../bar/baz`)
    if imp.startswith("./") or imp.startswith("../"):
        joined = posixpath.normpath(posixpath.join(source_dir, imp)) if source_dir else posixpath.normpath(imp)
        if joined in repo_files:
            return joined
        for ext in _JS_EXTS:
            if (joined + ext) in repo_files:
                return joined + ext
            if (joined + "/index" + ext) in repo_files:
                return joined + "/index" + ext
        return None

    # 2. Python relative imports (`.foo`, `..pkg.mod`, `.`)
    if imp.startswith("."):
        dots = len(imp) - len(imp.lstrip("."))
        remainder = imp.lstrip(".")
        base_parts = source_dir.split("/") if source_dir else []
        # 1 dot = current package; 2 dots = parent package; ...
        up = dots - 1
        if up > len(base_parts):
            return None
        anchor = base_parts[: len(base_parts) - up] if up > 0 else list(base_parts)
        rem_parts = [p for p in remainder.split(".") if p]
        candidates = anchor + rem_parts

        # Try full module path, then parent module (e.g. `from .auth import login` -> `auth.py`)
        for end in range(len(candidates), max(0, len(anchor) - 1), -1):
            sub = candidates[:end]
            if not sub:
                continue
            dotted = ".".join(sub)
            if dotted in exact_dotted:
                return exact_dotted[dotted]
        return None

    # 3. Direct POSIX file match (e.g. C/C++ `#include "dir/header.h"`)
    if "/" in imp:
        cand = posixpath.normpath(imp)
        if cand in repo_files:
            return cand
        if source_dir:
            rel_cand = posixpath.normpath(posixpath.join(source_dir, imp))
            if rel_cand in repo_files:
                return rel_cand

    # 4. Python absolute dotted imports (`a.b.c` or `a.b.func` -> `a/b.py`)
    clean = imp.replace("::", ".").strip(".")
    parts = [p for p in clean.split(".") if p]
    for end in range(len(parts), 0, -1):
        dotted = ".".join(parts[:end])
        if dotted in exact_dotted:
            return exact_dotted[dotted]
        matches = suffix_dotted.get(dotted)
        if matches and len(matches) == 1:
            return matches[0]

    return None


def _resolve_symbol_reference(
    raw_name: str,
    source_file: str,
    imported_files: set[str],
    symbols_by_file: dict[str, list[SymbolEntry]],
    symbols_by_qname: dict[str, list[SymbolEntry]],
    symbols_by_name: dict[str, list[SymbolEntry]],
    *,
    allowed_kinds: Optional[set[SymbolKind]] = None,
) -> Optional[SymbolEntry]:
    """
    Resolve a callee/base/handler reference using priority order:
      1. Same file
      2. Imported repo modules
      3. Unique repo-wide symbol name
    """
    name = (raw_name or "").strip()
    if not name:
        return None
    leaf = name.split(".")[-1]

    def match_in_list(cands: list[SymbolEntry]) -> Optional[SymbolEntry]:
        filtered = [
            s for s in cands
            if s.kind != SymbolKind.MODULE and (allowed_kinds is None or s.kind in allowed_kinds)
        ]
        # Exact qualified_name match first
        q_exact = [s for s in filtered if s.qualified_name == name]
        if len(q_exact) == 1:
            return q_exact[0]
        # Exact short name match
        n_exact = [s for s in filtered if s.name == name]
        if len(n_exact) == 1:
            return n_exact[0]
        # Dotted tail match (e.g. `repo.get_user` -> `get_user` or `Repo.get_user`)
        if "." in name:
            suffix_matches = [
                s for s in filtered
                if s.qualified_name.endswith("." + name) or s.name == leaf
            ]
            if len(suffix_matches) == 1:
                return suffix_matches[0]
        return None

    # 1. Same file
    hit = match_in_list(symbols_by_file.get(source_file, []))
    if hit is not None:
        return hit

    # 2. Imported modules
    imp_pool: list[SymbolEntry] = []
    for imp_file in imported_files:
        imp_pool.extend(symbols_by_file.get(imp_file, []))
    if imp_pool:
        hit = match_in_list(imp_pool)
        if hit is not None:
            return hit

    # 3. Unique repo-wide symbol
    q_global = [
        s for s in symbols_by_qname.get(name, [])
        if s.kind != SymbolKind.MODULE and (allowed_kinds is None or s.kind in allowed_kinds)
    ]
    if len(q_global) == 1:
        return q_global[0]

    n_global = [
        s for s in symbols_by_name.get(leaf if "." in name else name, [])
        if s.kind != SymbolKind.MODULE and (allowed_kinds is None or s.kind in allowed_kinds)
    ]
    if len(n_global) == 1:
        return n_global[0]

    return None


def _resolve_table_symbol(
    raw_table: str,
    tables_by_lower: dict[str, list[SymbolEntry]],
) -> Optional[SymbolEntry]:
    key = raw_table.strip().lower()
    if not key:
        return None
    for cand_key in (key, key + "s", key.rstrip("s")):
        hits = tables_by_lower.get(cand_key)
        if hits:
            # Prefer SQL_SCHEMA table if multiple (e.g. SQL table + ORM model table)
            sql_hits = [h for h in hits if h.language == "sql"]
            return sql_hits[0] if sql_hits else hits[0]
    return None


def build_code_graph(
    repo_id: str,
    symbols: list[SymbolEntry],
    raw_edges: list[GraphEdge],
    repo_files: set[str],
    *,
    save: bool = True,
) -> CodeGraphData:
    """
    Construct the repository code graph (symbols, resolved/unresolved edges, module dependencies)
    and optionally write `indexes/graph.json` atomically.
    """
    # 1. Deduplicate symbols by symbol_id
    unique_symbols: list[SymbolEntry] = []
    seen_sym_ids: set[str] = set()
    for sym in symbols:
        if sym.symbol_id not in seen_sym_ids:
            seen_sym_ids.add(sym.symbol_id)
            unique_symbols.append(sym)

    # 2. Build lookup indices
    symbols_by_file: dict[str, list[SymbolEntry]] = defaultdict(list)
    symbols_by_qname: dict[str, list[SymbolEntry]] = defaultdict(list)
    symbols_by_name: dict[str, list[SymbolEntry]] = defaultdict(list)
    tables_by_lower: dict[str, list[SymbolEntry]] = defaultdict(list)

    for sym in unique_symbols:
        symbols_by_file[sym.file_path].append(sym)
        symbols_by_qname[sym.qualified_name].append(sym)
        symbols_by_name[sym.name].append(sym)
        if sym.kind == SymbolKind.TABLE:
            tables_by_lower[sym.name.lower()].append(sym)

    exact_dotted, suffix_dotted = _build_file_lookup(repo_files)

    edge_map: dict[tuple[str, str, GraphEdgeKind], GraphEdge] = {}

    def add_edge(edge: GraphEdge) -> None:
        key = (edge.source_id, edge.target_id, edge.kind)
        existing = edge_map.get(key)
        if existing is None or (not existing.resolved and edge.resolved):
            edge_map[key] = edge

    # 3. Resolve IMPORTS edges & build module_dependencies / reverse_dependencies
    module_deps_set: dict[str, set[str]] = defaultdict(set)
    reverse_deps_set: dict[str, set[str]] = defaultdict(set)

    for sym in unique_symbols:
        if sym.kind != SymbolKind.MODULE or not sym.imports:
            continue
        src_file = sym.file_path
        for imp in sym.imports:
            target_file = _resolve_import_to_file(src_file, imp, repo_files, exact_dotted, suffix_dotted)
            if target_file and target_file != src_file:
                module_deps_set[src_file].add(target_file)
                reverse_deps_set[target_file].add(src_file)
                add_edge(
                    GraphEdge(
                        source_id=src_file,
                        target_id=target_file,
                        kind=GraphEdgeKind.IMPORTS,
                        source_file=src_file,
                        target_file=target_file,
                        resolved=True,
                    )
                )

    # 4. Resolve parser-emitted edges (DEFINES, INHERITS, ROUTES_TO, REFERENCES_TABLE)
    for edge in raw_edges:
        if edge.resolved:
            add_edge(edge)
            continue

        if edge.kind == GraphEdgeKind.INHERITS and edge.target_id.startswith("unresolved::"):
            base_name = edge.target_id[len("unresolved::") :]
            hit = _resolve_symbol_reference(
                base_name,
                edge.source_file,
                module_deps_set.get(edge.source_file, set()),
                symbols_by_file,
                symbols_by_qname,
                symbols_by_name,
                allowed_kinds={SymbolKind.CLASS},
            )
            if hit is not None:
                add_edge(
                    GraphEdge(
                        source_id=edge.source_id,
                        target_id=hit.symbol_id,
                        kind=GraphEdgeKind.INHERITS,
                        source_file=edge.source_file,
                        target_file=hit.file_path,
                        line_number=edge.line_number,
                        resolved=True,
                    )
                )
            else:
                add_edge(edge)
        elif edge.kind == GraphEdgeKind.ROUTES_TO and edge.target_id.startswith("unresolved::"):
            handler_name = edge.target_id[len("unresolved::") :]
            hit = _resolve_symbol_reference(
                handler_name,
                edge.source_file,
                module_deps_set.get(edge.source_file, set()),
                symbols_by_file,
                symbols_by_qname,
                symbols_by_name,
                allowed_kinds={SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CLASS},
            )
            if hit is not None:
                add_edge(
                    GraphEdge(
                        source_id=edge.source_id,
                        target_id=hit.symbol_id,
                        kind=GraphEdgeKind.ROUTES_TO,
                        source_file=edge.source_file,
                        target_file=hit.file_path,
                        line_number=edge.line_number,
                        resolved=True,
                    )
                )
            else:
                add_edge(edge)
        elif edge.kind == GraphEdgeKind.REFERENCES_TABLE and edge.target_id.startswith("unresolved::table:"):
            target_tbl = edge.target_id[len("unresolved::table:") :]
            hit = _resolve_table_symbol(target_tbl, tables_by_lower)
            if hit is not None and hit.symbol_id != edge.source_id:
                add_edge(
                    GraphEdge(
                        source_id=edge.source_id,
                        target_id=hit.symbol_id,
                        kind=GraphEdgeKind.REFERENCES_TABLE,
                        source_file=edge.source_file,
                        target_file=hit.file_path,
                        line_number=edge.line_number,
                        resolved=True,
                    )
                )
            else:
                add_edge(edge)
        else:
            add_edge(edge)

    # 5. Ensure DEFINES edge exists for every non-module symbol
    for sym in unique_symbols:
        if sym.kind != SymbolKind.MODULE:
            add_edge(
                GraphEdge(
                    source_id=sym.file_path,
                    target_id=sym.symbol_id,
                    kind=GraphEdgeKind.DEFINES,
                    source_file=sym.file_path,
                    target_file=sym.file_path,
                    line_number=sym.start_line,
                    resolved=True,
                )
            )

    # 6. Resolve CALLS edges from symbol.calls
    for sym in unique_symbols:
        if sym.kind not in {SymbolKind.FUNCTION, SymbolKind.METHOD} or not sym.calls:
            continue
        imp_files = module_deps_set.get(sym.file_path, set())
        for callee in sym.calls:
            if not callee or callee in _BUILTIN_CALLS or callee.split(".")[-1] in _BUILTIN_CALLS:
                continue
            hit = _resolve_symbol_reference(
                callee,
                sym.file_path,
                imp_files,
                symbols_by_file,
                symbols_by_qname,
                symbols_by_name,
                allowed_kinds={SymbolKind.FUNCTION, SymbolKind.METHOD, SymbolKind.CLASS},
            )
            if hit is not None and hit.symbol_id != sym.symbol_id:
                add_edge(
                    GraphEdge(
                        source_id=sym.symbol_id,
                        target_id=hit.symbol_id,
                        kind=GraphEdgeKind.CALLS,
                        source_file=sym.file_path,
                        target_file=hit.file_path,
                        line_number=sym.start_line,
                        resolved=True,
                    )
                )
            elif hit is None:
                add_edge(
                    GraphEdge(
                        source_id=sym.symbol_id,
                        target_id=f"unresolved::{callee}",
                        kind=GraphEdgeKind.CALLS,
                        source_file=sym.file_path,
                        target_file=None,
                        line_number=sym.start_line,
                        resolved=False,
                    )
                )

    module_dependencies = {k: sorted(v) for k, v in sorted(module_deps_set.items()) if v}
    reverse_dependencies = {k: sorted(v) for k, v in sorted(reverse_deps_set.items()) if v}

    graph = CodeGraphData(
        repo_id=repo_id,
        symbols=unique_symbols,
        edges=list(edge_map.values()),
        module_dependencies=module_dependencies,
        reverse_dependencies=reverse_dependencies,
    )

    if save:
        out_path: Path = settings.repo_index_file(repo_id, GRAPH_FILE)
        write_json_atomic(out_path, graph.model_dump(mode="json"))

    return graph
