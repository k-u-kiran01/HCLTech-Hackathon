"""
Agent 2 — Code-aware parser (Partition 2).

Supports:
  1. Python via stdlib `ast`:
     - Module chunk (docstring, imports, top-level assignments)
     - Class header chunk (decorators, signature, docstring, fields, method signatures) + INHERITS edges
     - One chunk per function/method (decorators, docstring, body) with calls extracted
     - Framework extraction: FastAPI/Flask routes, Django urls.py routes, Django/SQLAlchemy model tables
  2. Other languages via `tree_sitter_language_pack` (supports both v0.7 `get_parser` and v2 `get_language`),
     gracefully falling back to a language-aware regex declaration scanner if grammars are unavailable.
  3. Oversized symbols split on line boundaries with `chunk_overlap_chars` and accurate line ranges.
"""

from __future__ import annotations

import ast
import logging
import re
import threading
from pathlib import Path, PurePosixPath
from typing import Optional

from app.config import settings
from app.core.storage import make_evidence_id, make_symbol_id, normalize_rel_path
from app.preprocessing import (
    ParsedFile,
    is_test_code_file,
    read_text_safe,
    split_lines_with_overlap,
)
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.graph import GraphEdge, GraphEdgeKind, SymbolEntry, SymbolKind
from app.schemas.repository import FailedFileRecord, FileManifestEntry

logger = logging.getLogger(__name__)

# Cache tree-sitter availability per language so missing/offline grammars never repeat failed downloads.
_TS_LOCK = threading.Lock()
_TS_PARSERS: dict[str, object | None] = {}

_HTTP_METHODS = {"get", "post", "put", "delete", "patch", "options", "head", "websocket"}
_MODEL_BASES = {
    "Model",
    "models.Model",
    "AbstractUser",
    "AbstractBaseUser",
    "PermissionsMixin",
    "Base",
    "DeclarativeBase",
    "db.Model",
    "SQLModel",
}


def parse_code_file(repo_id: str, entry: FileManifestEntry, abs_path: Path) -> ParsedFile:
    """Parse a source code file into code-aware EvidenceObjects, SymbolEntries, and GraphEdges."""
    rel_path = normalize_rel_path(entry.relative_path)
    language = (entry.language or "").lower() or None
    is_test = is_test_code_file(rel_path)

    text, _ = read_text_safe(abs_path)
    if not text.strip():
        return ParsedFile()

    if language == "python":
        return _parse_python(repo_id, rel_path, text, is_test, entry)

    # Other languages: try tree-sitter first, fallback to regex scanner
    if language:
        ts_parser = _get_tree_sitter_parser(language)
        if ts_parser is not None:
            try:
                return _parse_with_tree_sitter(repo_id, rel_path, text, language, is_test, ts_parser)
            except Exception as exc:  # noqa: BLE001
                logger.debug("tree-sitter parse failed for %s (%s): %s; using regex scanner", rel_path, language, exc)

    return _parse_with_regex(repo_id, rel_path, text, language, is_test)


# ==============================================================================
# Python AST parser
# ==============================================================================
def _module_qualified_name(rel_path: str) -> str:
    p = PurePosixPath(rel_path)
    parts = list(p.parts)
    if parts:
        stem = PurePosixPath(parts[-1]).stem
        if stem == "__init__" and len(parts) > 1:
            parts = parts[:-1]
        else:
            parts[-1] = stem
    return ".".join(parts) or rel_path


def _camel_to_snake(name: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


def _safe_unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001
        return ""


def _extract_attr_chain(node: ast.AST) -> Optional[str]:
    """Turn ast.Name / ast.Attribute into dotted string, stripping leading self./cls."""
    parts: list[str] = []
    cur: Optional[ast.AST] = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    else:
        return None
    parts.reverse()
    if len(parts) >= 2 and parts[0] in ("self", "cls"):
        parts = parts[1:]
    return ".".join(parts) if parts else None


def _extract_calls_in_body(body: list[ast.AST]) -> list[str]:
    """Collect unique callee names from a function/method body without descending into nested defs/classes."""
    calls: list[str] = []
    seen: set[str] = set()

    def walk(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Call):
            callee = _extract_attr_chain(node.func)
            if callee and callee not in seen:
                seen.add(callee)
                calls.append(callee)
        for child in ast.iter_child_nodes(node):
            walk(child)

    for stmt in body:
        walk(stmt)
    return calls


def _format_func_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    args_str = _safe_unparse(node.args)
    ret_str = f" -> {_safe_unparse(node.returns)}" if node.returns is not None else ""
    return f"{prefix} {node.name}({args_str}){ret_str}:"


def _format_class_signature(node: ast.ClassDef) -> str:
    bases = [_safe_unparse(b) for b in node.bases if _safe_unparse(b)]
    if bases:
        return f"class {node.name}({', '.join(bases)}):"
    return f"class {node.name}:"


def _string_literal(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _join_route_path(prefix: str, path: str) -> str:
    prefix = prefix.strip()
    path = path.strip()
    if not prefix:
        return path if path.startswith("/") else "/" + path
    p1 = prefix.rstrip("/")
    p2 = path.lstrip("/")
    combined = f"{p1}/{p2}" if p2 else (p1 or "/")
    return combined if combined.startswith("/") else "/" + combined


def _detect_router_prefixes(tree: ast.Module) -> dict[str, str]:
    """Find `router = APIRouter(prefix="/api")` or `bp = Blueprint(..., url_prefix="/x")`."""
    prefixes: dict[str, str] = {}
    for stmt in tree.body:
        target_name: Optional[str] = None
        value: Optional[ast.AST] = None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target_name = stmt.targets[0].id
            value = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            target_name = stmt.target.id
            value = stmt.value
        if not target_name or not isinstance(value, ast.Call):
            continue
        callee = _extract_attr_chain(value.func) or ""
        short = callee.split(".")[-1]
        if short in {"APIRouter", "Blueprint", "FastAPI"}:
            for kw in value.keywords:
                if kw.arg in {"prefix", "url_prefix"}:
                    val = _string_literal(kw.value)
                    if val is not None:
                        prefixes[target_name] = val
    return prefixes


def _extract_decorator_routes(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    router_prefixes: dict[str, str],
) -> list[str]:
    """Return list of 'METHOD /path' strings from FastAPI/Flask route decorators."""
    routes: list[str] = []
    for dec in node.decorator_list:
        if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
            continue
        attr = dec.func.attr.lower()
        owner = _extract_attr_chain(dec.func.value) or ""
        prefix = router_prefixes.get(owner.split(".")[-1], "")

        path_val: Optional[str] = None
        if dec.args:
            path_val = _string_literal(dec.args[0])
        if path_val is None:
            for kw in dec.keywords:
                if kw.arg in {"path", "rule"}:
                    path_val = _string_literal(kw.value)
                    break
        if path_val is None:
            continue

        full_path = _join_route_path(prefix, path_val)

        if attr in _HTTP_METHODS:
            method = "WS" if attr == "websocket" else attr.upper()
            routes.append(f"{method} {full_path}")
        elif attr in {"route", "api_route"}:
            methods: list[str] = []
            for kw in dec.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
                    for elt in kw.value.elts:
                        s = _string_literal(elt)
                        if s:
                            methods.append(s.upper())
            if not methods:
                methods = ["GET"]
            for m in methods:
                routes.append(f"{m} {full_path}")
    return routes


def _extract_django_urls(
    tree: ast.Module,
    rel_path: str,
    lines: list[str],
    imports: list[str],
) -> tuple[list[SymbolEntry], list[GraphEdge]]:
    """Extract Django `path()`, `re_path()`, `url()` entries in urls.py or modules importing django.urls."""
    is_urls_file = PurePosixPath(rel_path).name == "urls.py" or any("django.urls" in imp for imp in imports)
    if not is_urls_file:
        return [], []

    symbols: list[SymbolEntry] = []
    edges: list[GraphEdge] = []
    seen_routes: set[str] = set()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _extract_attr_chain(node.func) or ""
        short = callee.split(".")[-1]
        if short not in {"path", "re_path", "url"} or len(node.args) < 2:
            continue
        raw_route = _string_literal(node.args[0])
        if raw_route is None:
            continue
        cleaned = raw_route.lstrip("^").rstrip("$")
        route_path = cleaned if cleaned.startswith("/") else "/" + cleaned
        route_str = f"ANY {route_path}"
        if route_str in seen_routes:
            continue
        seen_routes.add(route_str)

        start_line = getattr(node, "lineno", 1)
        end_line = getattr(node, "end_lineno", start_line) or start_line
        qname = f"endpoint:{route_str}"
        sym_id = make_symbol_id(rel_path, qname)

        # Extract target view name
        view_arg = node.args[1]
        view_name: Optional[str] = None
        if isinstance(view_arg, ast.Call):
            # e.g. MyView.as_view() or include("app.urls")
            inner = _extract_attr_chain(view_arg.func)
            if inner and inner.endswith(".as_view"):
                view_name = inner[: -len(".as_view")]
            elif inner and inner.split(".")[-1] == "include" and view_arg.args:
                inc = _string_literal(view_arg.args[0])
                if inc:
                    view_name = inc
            else:
                view_name = inner
        else:
            view_name = _extract_attr_chain(view_arg)

        symbols.append(
            SymbolEntry(
                symbol_id=sym_id,
                name=route_str,
                qualified_name=qname,
                kind=SymbolKind.ENDPOINT,
                file_path=rel_path,
                start_line=start_line,
                end_line=end_line,
                language="python",
                route=route_str,
                calls=[view_name] if view_name else [],
            )
        )
        if view_name:
            edges.append(
                GraphEdge(
                    source_id=sym_id,
                    target_id=f"unresolved::{view_name}",
                    kind=GraphEdgeKind.ROUTES_TO,
                    source_file=rel_path,
                    line_number=start_line,
                    resolved=False,
                )
            )
    return symbols, edges


def _detect_model_table(node: ast.ClassDef) -> tuple[Optional[str], list[str]]:
    """
    Detect Django / SQLAlchemy model classes.
    Returns (table_name_or_None, foreign_key_targets).
    """
    base_names = {_safe_unparse(b) for b in node.bases}
    base_shorts = {b.split(".")[-1] for b in base_names if b}
    has_model_base = bool(base_names & _MODEL_BASES) or bool(base_shorts & {"Model", "DeclarativeBase", "SQLModel", "AbstractUser", "AbstractBaseUser"})

    tablename: Optional[str] = None
    fk_targets: list[str] = []

    for stmt in node.body:
        # SQLAlchemy __tablename__ = "users"
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name) and t.id == "__tablename__":
                    val = _string_literal(stmt.value)
                    if val:
                        tablename = val
        # Django class Meta: db_table = "users"
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
            for mstmt in stmt.body:
                if isinstance(mstmt, ast.Assign):
                    for t in mstmt.targets:
                        if isinstance(t, ast.Name) and t.id == "db_table":
                            val = _string_literal(mstmt.value)
                            if val:
                                tablename = val
        # ForeignKey("other_table.id") or models.ForeignKey(OtherModel, ...)
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Call):
                cname = (_extract_attr_chain(sub.func) or "").split(".")[-1]
                if cname in {"ForeignKey", "OneToOneField", "ManyToManyField"} and sub.args:
                    arg0 = sub.args[0]
                    sval = _string_literal(arg0)
                    if sval:
                        # SQLAlchemy "users.id" or Django "app.Model"
                        fk_targets.append(sval.split(".")[0])
                    else:
                        ref = _extract_attr_chain(arg0)
                        if ref:
                            fk_targets.append(ref.split(".")[-1])

    if tablename:
        return tablename, list(dict.fromkeys(fk_targets))
    if has_model_base:
        return _camel_to_snake(node.name), list(dict.fromkeys(fk_targets))
    return None, []


def _parse_python(
    repo_id: str,
    rel_path: str,
    text: str,
    is_test: bool,
    entry: FileManifestEntry,
) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    total_lines = max(1, len(lines))

    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError as exc:
        result.failures.append(
            FailedFileRecord(
                relative_path=rel_path,
                category=entry.category,
                stage="parsing",
                reason=f"Python AST SyntaxError at line {exc.lineno}: {exc.msg}",
                fallback_applied=True,
            )
        )
        fallback = _parse_with_regex(repo_id, rel_path, text, "python", is_test)
        result.evidence.extend(fallback.evidence)
        result.symbols.extend(fallback.symbols)
        result.edges.extend(fallback.edges)
        return result

    base_meta: dict[str, object] = {"is_test": True} if is_test else {}

    # 1. Collect module-level imports
    imports: list[str] = []
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name and alias.name not in imports:
                    imports.append(alias.name)
        elif isinstance(stmt, ast.ImportFrom):
            dots = "." * (stmt.level or 0)
            mod = stmt.module or ""
            base_imp = f"{dots}{mod}"
            if base_imp and base_imp not in imports:
                imports.append(base_imp)
            for alias in stmt.names:
                if alias.name and alias.name != "*":
                    sub_imp = f"{base_imp}.{alias.name}" if mod else f"{dots}{alias.name}"
                    if sub_imp not in imports:
                        imports.append(sub_imp)

    mod_qname = _module_qualified_name(rel_path)
    mod_sym_id = make_symbol_id(rel_path, mod_qname)
    mod_doc = ast.get_docstring(tree)
    result.symbols.append(
        SymbolEntry(
            symbol_id=mod_sym_id,
            name=mod_qname.split(".")[-1],
            qualified_name=mod_qname,
            kind=SymbolKind.MODULE,
            file_path=rel_path,
            start_line=1,
            end_line=total_lines,
            language="python",
            docstring=mod_doc,
            imports=imports,
        )
    )

    router_prefixes = _detect_router_prefixes(tree)

    # 2. Django urls.py routes
    django_syms, django_edges = _extract_django_urls(tree, rel_path, lines, imports)
    result.symbols.extend(django_syms)
    result.edges.extend(django_edges)

    # 3. Walk top-level statements: collect module-level lines + visit functions/classes
    module_stmt_lines: list[tuple[int, int]] = []
    has_defs_or_classes = False

    def emit_chunk_windows(
        chunk_lines: list[str],
        start_line: int,
        summary: str,
        symbol_ids: list[str],
        symbol_names: list[str],
        kind: str,
        extra_meta: Optional[dict[str, object]] = None,
    ) -> None:
        meta = dict(base_meta)
        if extra_meta:
            meta.update(extra_meta)
        windows = split_lines_with_overlap(
            chunk_lines,
            start_line=start_line,
            max_chars=settings.chunk_max_chars,
            overlap_chars=settings.chunk_overlap_chars,
        )
        for part_idx, (s_l, e_l, content) in enumerate(windows):
            if not content.strip():
                continue
            part_summary = summary if len(windows) == 1 else f"{summary} (part {part_idx + 1}/{len(windows)})"
            ev_id = make_evidence_id(rel_path, s_l, e_l, None, part_idx, kind)
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.CODE,
                    file_path=rel_path,
                    content=content,
                    summary=part_summary,
                    start_line=s_l,
                    end_line=e_l,
                    symbol_names=list(dict.fromkeys(symbol_names)),
                    symbol_ids=list(dict.fromkeys(symbol_ids)),
                    language="python",
                    metadata=meta,
                )
            )

    def handle_function(
        fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
        class_prefix: Optional[str],
    ) -> None:
        dec_lines = [d.lineno for d in fn_node.decorator_list]
        start_l = min([fn_node.lineno] + dec_lines)
        end_l = fn_node.end_lineno or fn_node.lineno
        qname = f"{class_prefix}.{fn_node.name}" if class_prefix else fn_node.name
        sym_id = make_symbol_id(rel_path, qname)
        kind = SymbolKind.METHOD if class_prefix else SymbolKind.FUNCTION
        sig = _format_func_signature(fn_node)
        doc = ast.get_docstring(fn_node)
        calls = _extract_calls_in_body(fn_node.body)

        result.symbols.append(
            SymbolEntry(
                symbol_id=sym_id,
                name=fn_node.name,
                qualified_name=qname,
                kind=kind,
                file_path=rel_path,
                start_line=start_l,
                end_line=end_l,
                language="python",
                signature=sig,
                docstring=doc,
                calls=calls,
            )
        )
        result.edges.append(
            GraphEdge(
                source_id=rel_path,
                target_id=sym_id,
                kind=GraphEdgeKind.DEFINES,
                source_file=rel_path,
                target_file=rel_path,
                line_number=start_l,
                resolved=True,
            )
        )

        chunk_sym_ids = [sym_id]
        chunk_sym_names = [fn_node.name, qname]
        extra_meta: dict[str, object] = {}

        # FastAPI / Flask decorators
        routes = _extract_decorator_routes(fn_node, router_prefixes)
        if routes:
            extra_meta["routes"] = routes
            for route in routes:
                ep_qname = f"endpoint:{route}"
                ep_sym_id = make_symbol_id(rel_path, ep_qname)
                result.symbols.append(
                    SymbolEntry(
                        symbol_id=ep_sym_id,
                        name=route,
                        qualified_name=ep_qname,
                        kind=SymbolKind.ENDPOINT,
                        file_path=rel_path,
                        start_line=start_l,
                        end_line=end_l,
                        language="python",
                        route=route,
                        signature=sig,
                        docstring=doc,
                    )
                )
                result.edges.append(
                    GraphEdge(
                        source_id=ep_sym_id,
                        target_id=sym_id,
                        kind=GraphEdgeKind.ROUTES_TO,
                        source_file=rel_path,
                        target_file=rel_path,
                        line_number=start_l,
                        resolved=True,
                    )
                )
                chunk_sym_ids.append(ep_sym_id)
                chunk_sym_names.append(route)

        fn_lines = lines[start_l - 1 : end_l]
        emit_chunk_windows(
            fn_lines,
            start_line=start_l,
            summary=f"{kind.value} {qname} in {rel_path}",
            symbol_ids=chunk_sym_ids,
            symbol_names=chunk_sym_names,
            kind=kind.value,
            extra_meta=extra_meta,
        )

    def handle_class(cls_node: ast.ClassDef, outer_prefix: Optional[str]) -> None:
        dec_lines = [d.lineno for d in cls_node.decorator_list]
        start_l = min([cls_node.lineno] + dec_lines)
        end_l = cls_node.end_lineno or cls_node.lineno
        qname = f"{outer_prefix}.{cls_node.name}" if outer_prefix else cls_node.name
        sym_id = make_symbol_id(rel_path, qname)
        sig = _format_class_signature(cls_node)
        doc = ast.get_docstring(cls_node)

        result.symbols.append(
            SymbolEntry(
                symbol_id=sym_id,
                name=cls_node.name,
                qualified_name=qname,
                kind=SymbolKind.CLASS,
                file_path=rel_path,
                start_line=start_l,
                end_line=end_l,
                language="python",
                signature=sig,
                docstring=doc,
            )
        )
        result.edges.append(
            GraphEdge(
                source_id=rel_path,
                target_id=sym_id,
                kind=GraphEdgeKind.DEFINES,
                source_file=rel_path,
                target_file=rel_path,
                line_number=start_l,
                resolved=True,
            )
        )

        # Inheritance edges (resolved in code_graph.py)
        for base in cls_node.bases:
            bname = _extract_attr_chain(base) or _safe_unparse(base)
            if bname and bname not in {"object"}:
                result.edges.append(
                    GraphEdge(
                        source_id=sym_id,
                        target_id=f"unresolved::{bname}",
                        kind=GraphEdgeKind.INHERITS,
                        source_file=rel_path,
                        line_number=cls_node.lineno,
                        resolved=False,
                    )
                )

        chunk_sym_ids = [sym_id]
        chunk_sym_names = [cls_node.name, qname]
        extra_meta: dict[str, object] = {}

        # Django / SQLAlchemy model table detection
        table_name, fk_targets = _detect_model_table(cls_node)
        if table_name:
            tbl_qname = f"table:{table_name}"
            tbl_sym_id = make_symbol_id(rel_path, tbl_qname)
            result.symbols.append(
                SymbolEntry(
                    symbol_id=tbl_sym_id,
                    name=table_name,
                    qualified_name=tbl_qname,
                    kind=SymbolKind.TABLE,
                    file_path=rel_path,
                    start_line=start_l,
                    end_line=end_l,
                    language="python",
                    signature=f"TABLE {table_name} (model {qname})",
                    docstring=doc,
                )
            )
            result.edges.append(
                GraphEdge(
                    source_id=sym_id,
                    target_id=tbl_sym_id,
                    kind=GraphEdgeKind.DEFINES,
                    source_file=rel_path,
                    target_file=rel_path,
                    line_number=start_l,
                    resolved=True,
                )
            )
            for fk in fk_targets:
                result.edges.append(
                    GraphEdge(
                        source_id=tbl_sym_id,
                        target_id=f"unresolved::table:{fk}",
                        kind=GraphEdgeKind.REFERENCES_TABLE,
                        source_file=rel_path,
                        line_number=start_l,
                        resolved=False,
                    )
                )
            chunk_sym_ids.append(tbl_sym_id)
            chunk_sym_names.append(table_name)
            extra_meta["table_name"] = table_name

        # Build class header chunk: decorators + class signature + docstring + field assignments + method signature list
        header_end_l = cls_node.lineno
        header_lines: list[str] = list(lines[start_l - 1 : cls_node.lineno])
        method_sigs: list[str] = []
        nested_methods: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        nested_classes: list[ast.ClassDef] = []

        for item in cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nested_methods.append(item)
                method_sigs.append(f"    {_format_func_signature(item)} ...")
            elif isinstance(item, ast.ClassDef):
                if item.name == "Meta":
                    # Include Django Meta inside class header
                    i_end = item.end_lineno or item.lineno
                    header_lines.extend(lines[item.lineno - 1 : i_end])
                    header_end_l = max(header_end_l, i_end)
                else:
                    nested_classes.append(item)
            else:
                i_end = item.end_lineno or item.lineno
                header_lines.extend(lines[item.lineno - 1 : i_end])
                header_end_l = max(header_end_l, i_end)

        if method_sigs:
            header_lines.append("    # Methods:")
            header_lines.extend(method_sigs)

        header_text = "\n".join(header_lines).strip()
        if header_text:
            if len(header_text) <= settings.chunk_max_chars:
                ev_id = make_evidence_id(rel_path, start_l, header_end_l, None, 0, "class")
                meta = dict(base_meta)
                meta.update(extra_meta)
                result.evidence.append(
                    EvidenceObject(
                        evidence_id=ev_id,
                        repo_id=repo_id,
                        modality=Modality.CODE,
                        file_path=rel_path,
                        content=header_text,
                        summary=f"class {qname} header in {rel_path}",
                        start_line=start_l,
                        end_line=header_end_l,
                        symbol_names=list(dict.fromkeys(chunk_sym_names)),
                        symbol_ids=list(dict.fromkeys(chunk_sym_ids)),
                        language="python",
                        metadata=meta,
                    )
                )
            else:
                emit_chunk_windows(
                    header_lines,
                    start_line=start_l,
                    summary=f"class {qname} header in {rel_path}",
                    symbol_ids=chunk_sym_ids,
                    symbol_names=chunk_sym_names,
                    kind="class",
                    extra_meta=extra_meta,
                )

        # Emit individual chunks for each method and nested class
        for m in nested_methods:
            handle_function(m, class_prefix=qname)
        for nc in nested_classes:
            handle_class(nc, outer_prefix=qname)

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            has_defs_or_classes = True
            handle_function(stmt, class_prefix=None)
        elif isinstance(stmt, ast.ClassDef):
            has_defs_or_classes = True
            handle_class(stmt, outer_prefix=None)
        else:
            s_l = getattr(stmt, "lineno", None)
            e_l = getattr(stmt, "end_lineno", s_l)
            if s_l is not None and e_l is not None:
                module_stmt_lines.append((s_l, e_l))

    # 4. Module chunk: docstring + imports + top-level statements
    if not has_defs_or_classes:
        ep_ids = [s.symbol_id for s in django_syms]
        ep_names = [s.name for s in django_syms]
        emit_chunk_windows(
            lines,
            start_line=1,
            summary=f"module {mod_qname} ({rel_path})",
            symbol_ids=[mod_sym_id] + ep_ids,
            symbol_names=[mod_qname] + ep_names,
            kind="module",
        )
    elif module_stmt_lines:
        mod_start = module_stmt_lines[0][0]
        mod_end = module_stmt_lines[-1][1]
        collected_lines: list[str] = []
        for s_l, e_l in module_stmt_lines:
            collected_lines.extend(lines[s_l - 1 : e_l])
        ep_ids = [s.symbol_id for s in django_syms]
        ep_names = [s.name for s in django_syms]
        mod_text = "\n".join(collected_lines).strip()
        if mod_text:
            if len(mod_text) <= settings.chunk_max_chars:
                ev_id = make_evidence_id(rel_path, mod_start, mod_end, None, 0, "module")
                result.evidence.append(
                    EvidenceObject(
                        evidence_id=ev_id,
                        repo_id=repo_id,
                        modality=Modality.CODE,
                        file_path=rel_path,
                        content=mod_text,
                        summary=f"module {mod_qname} imports & globals ({rel_path})",
                        start_line=mod_start,
                        end_line=mod_end,
                        symbol_names=list(dict.fromkeys([mod_qname] + ep_names)),
                        symbol_ids=list(dict.fromkeys([mod_sym_id] + ep_ids)),
                        language="python",
                        metadata=dict(base_meta),
                    )
                )
            else:
                emit_chunk_windows(
                    collected_lines,
                    start_line=mod_start,
                    summary=f"module {mod_qname} imports & globals ({rel_path})",
                    symbol_ids=[mod_sym_id] + ep_ids,
                    symbol_names=[mod_qname] + ep_names,
                    kind="module",
                )

    return result


# ==============================================================================
# Tree-sitter parser (non-Python languages, optional at runtime)
# ==============================================================================
def _get_tree_sitter_parser(language: str):
    """Return a cached tree-sitter Parser for `language`, or None if unavailable."""
    with _TS_LOCK:
        if language in _TS_PARSERS:
            return _TS_PARSERS[language]
        parser = None
        try:
            import tree_sitter_language_pack as tslp

            if hasattr(tslp, "get_parser"):
                parser = tslp.get_parser(language)
            elif hasattr(tslp, "get_language"):
                import tree_sitter

                lang_obj = tslp.get_language(language)
                parser = tree_sitter.Parser(lang_obj)
        except Exception as exc:  # noqa: BLE001
            logger.debug("tree-sitter unavailable for %s: %s", language, exc)
            parser = None
        _TS_PARSERS[language] = parser
        return parser


_TS_FUNC_TYPES = {
    "function_declaration",
    "function_definition",
    "method_definition",
    "method_declaration",
    "function_item",
    "arrow_function",
    "constructor_declaration",
    "function",
}
_TS_CLASS_TYPES = {
    "class_declaration",
    "class_definition",
    "class_specifier",
    "struct_item",
    "struct_specifier",
    "type_declaration",
    "interface_declaration",
    "impl_item",
    "trait_item",
}
_TS_IMPORT_TYPES = {
    "import_statement",
    "import_declaration",
    "use_declaration",
    "preproc_include",
    "using_directive",
    "namespace_use_declaration",
}
_TS_CALL_TYPES = {"call_expression", "method_invocation", "invocation_expression", "call"}


def _ts_node_name(node, source_bytes: bytes) -> Optional[str]:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return source_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace").strip()
    for child in node.children:
        if child.type in {"identifier", "type_identifier", "property_identifier", "field_identifier"}:
            return source_bytes[child.start_byte : child.end_byte].decode("utf-8", errors="replace").strip()
    return None


def _ts_extract_calls(node, source_bytes: bytes) -> list[str]:
    calls: list[str] = []
    seen: set[str] = set()

    def walk(cur) -> None:
        if cur.type in _TS_CALL_TYPES:
            fn = cur.child_by_field_name("function") or cur.child_by_field_name("name")
            if fn is not None:
                raw = source_bytes[fn.start_byte : fn.end_byte].decode("utf-8", errors="replace").strip()
                raw = re.sub(r"^(this|self)\.", "", raw)
                if raw and len(raw) <= 80 and raw not in seen:
                    seen.add(raw)
                    calls.append(raw)
        for ch in cur.children:
            if ch.type not in _TS_FUNC_TYPES and ch.type not in _TS_CLASS_TYPES:
                walk(ch)

    walk(node)
    return calls


def _parse_with_tree_sitter(
    repo_id: str,
    rel_path: str,
    text: str,
    language: str,
    is_test: bool,
    parser,
) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    total_lines = max(1, len(lines))
    source_bytes = text.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    base_meta: dict[str, object] = {"is_test": True} if is_test else {}
    mod_qname = _module_qualified_name(rel_path)
    mod_sym_id = make_symbol_id(rel_path, mod_qname)
    imports: list[str] = []
    decls_found = False

    def collect_imports(node) -> None:
        if node.type in _TS_IMPORT_TYPES:
            raw = source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
            for m in re.findall(r'["\']([^"\']+)["\']', raw):
                if m not in imports:
                    imports.append(m)
            for m in re.findall(r"\b(?:import|use)\s+([A-Za-z0-9_.:/]+)", raw):
                if m not in imports:
                    imports.append(m)
        for ch in node.children:
            collect_imports(ch)

    collect_imports(root)

    result.symbols.append(
        SymbolEntry(
            symbol_id=mod_sym_id,
            name=mod_qname.split(".")[-1],
            qualified_name=mod_qname,
            kind=SymbolKind.MODULE,
            file_path=rel_path,
            start_line=1,
            end_line=total_lines,
            language=language,
            imports=imports,
        )
    )

    def emit_decl(node, kind: SymbolKind, name: str, class_prefix: Optional[str]) -> None:
        nonlocal decls_found
        decls_found = True
        s_l = node.start_point[0] + 1
        e_l = max(s_l, node.end_point[0] + 1)
        qname = f"{class_prefix}.{name}" if class_prefix else name
        sym_id = make_symbol_id(rel_path, qname)
        calls = _ts_extract_calls(node, source_bytes) if kind in (SymbolKind.FUNCTION, SymbolKind.METHOD) else []
        sig = lines[s_l - 1].strip() if 1 <= s_l <= len(lines) else name

        result.symbols.append(
            SymbolEntry(
                symbol_id=sym_id,
                name=name,
                qualified_name=qname,
                kind=kind,
                file_path=rel_path,
                start_line=s_l,
                end_line=e_l,
                language=language,
                signature=sig,
                calls=calls,
            )
        )
        result.edges.append(
            GraphEdge(
                source_id=rel_path,
                target_id=sym_id,
                kind=GraphEdgeKind.DEFINES,
                source_file=rel_path,
                target_file=rel_path,
                line_number=s_l,
                resolved=True,
            )
        )

        chunk_lines = lines[s_l - 1 : e_l]
        windows = split_lines_with_overlap(chunk_lines, s_l, settings.chunk_max_chars, settings.chunk_overlap_chars)
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, kind.value)
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.CODE,
                    file_path=rel_path,
                    content=content,
                    summary=f"{kind.value} {qname} in {rel_path}",
                    start_line=ws,
                    end_line=we,
                    symbol_names=list(dict.fromkeys([name, qname])),
                    symbol_ids=[sym_id],
                    language=language,
                    metadata=dict(base_meta),
                )
            )

    def walk_decls(node, class_prefix: Optional[str] = None) -> None:
        if node.type in _TS_CLASS_TYPES:
            cname = _ts_node_name(node, source_bytes)
            if cname:
                emit_decl(node, SymbolKind.CLASS, cname, class_prefix)
                next_prefix = f"{class_prefix}.{cname}" if class_prefix else cname
                for ch in node.children:
                    walk_decls(ch, next_prefix)
                return
        elif node.type in _TS_FUNC_TYPES:
            fname = _ts_node_name(node, source_bytes)
            if fname:
                kind = SymbolKind.METHOD if class_prefix else SymbolKind.FUNCTION
                emit_decl(node, kind, fname, class_prefix)
                return
        for ch in node.children:
            walk_decls(ch, class_prefix)

    walk_decls(root)

    if not decls_found:
        windows = split_lines_with_overlap(lines, 1, settings.chunk_max_chars, settings.chunk_overlap_chars)
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "module")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.CODE,
                    file_path=rel_path,
                    content=content,
                    summary=f"module {mod_qname} ({rel_path})",
                    start_line=ws,
                    end_line=we,
                    symbol_names=[mod_qname],
                    symbol_ids=[mod_sym_id],
                    language=language,
                    metadata=dict(base_meta),
                )
            )

    return result


# ==============================================================================
# Regex declaration scanner fallback (non-Python or SyntaxError)
# ==============================================================================
_REGEX_IMPORT_PATTERNS = (
    re.compile(r'^\s*import\s+.*?\s+from\s+["\']([^"\']+)["\']'),
    re.compile(r'^\s*import\s+["\']([^"\']+)["\']'),
    re.compile(r'^\s*(?:const|let|var)\s+.*?=\s*require\(\s*["\']([^"\']+)["\']\s*\)'),
    re.compile(r"^\s*import\s+([A-Za-z0-9_.*]+)\s*;"),
    re.compile(r"^\s*from\s+(\.+[A-Za-z0-9_.]*|[A-Za-z0-9_.]+)\s+import\b"),
    re.compile(r"^\s*#include\s+[\"<]([^\">]+)[\">]"),
    re.compile(r"^\s*use\s+([A-Za-z0-9_:]+)"),
)

_REGEX_CLASS_PATTERNS = (
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+|public\s+|private\s+|protected\s+|internal\s+|final\s+|sealed\s+)*(?:class|interface|struct|trait|enum)\s+([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"^\s*type\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:struct|interface)\b"),
)

_REGEX_FUNC_PATTERNS = (
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*(?::[^=]+)?=>"),
    re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*[<(]"),
    re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\("),
    re.compile(r"^\s*(?:public|private|protected|static|final|synchronized|override|virtual|async|\s)+[A-Za-z0-9_<>\[\], ?]+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*(?:\{|throws)"),
)

_REGEX_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)\s*\(")
_CALL_KEYWORDS = frozenset(
    {"if", "for", "while", "switch", "catch", "return", "sizeof", "typeof", "new", "function", "def", "class", "print"}
)
_EXPRESS_ROUTE_RE = re.compile(
    r"\b(?:app|router)\.(get|post|put|delete|patch|options|head)\s*\(\s*['\"]([^'\"]+)['\"]", re.I
)


def _find_block_end(lines: list[str], start_idx: int, language: Optional[str]) -> int:
    """Estimate the 0-based inclusive end line of a declaration using brace or indent depth."""
    n = len(lines)
    if language in {"python", "ruby"}:
        base_indent = len(lines[start_idx]) - len(lines[start_idx].lstrip(" \t"))
        end = start_idx
        for i in range(start_idx + 1, n):
            stripped = lines[i].strip()
            if not stripped:
                continue
            indent = len(lines[i]) - len(lines[i].lstrip(" \t"))
            if indent <= base_indent:
                break
            end = i
        return end

    # Brace-delimited languages
    depth = 0
    saw_brace = False
    for i in range(start_idx, n):
        line = lines[i]
        opens = line.count("{")
        closes = line.count("}")
        if opens > 0:
            saw_brace = True
        depth += opens - closes
        if saw_brace and depth <= 0:
            return i
        if not saw_brace and i > start_idx + 5:
            return start_idx
    return min(n - 1, start_idx + 80)


def _parse_with_regex(
    repo_id: str,
    rel_path: str,
    text: str,
    language: Optional[str],
    is_test: bool,
) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    total_lines = max(1, len(lines))
    base_meta: dict[str, object] = {"is_test": True} if is_test else {}

    mod_qname = _module_qualified_name(rel_path)
    mod_sym_id = make_symbol_id(rel_path, mod_qname)

    imports: list[str] = []
    decls: list[tuple[SymbolKind, str, int, int]] = []  # (kind, name, start_1based, end_1based)

    for idx, line in enumerate(lines):
        for pat in _REGEX_IMPORT_PATTERNS:
            m = pat.match(line)
            if m:
                imp = m.group(1).strip()
                if imp and imp not in imports:
                    imports.append(imp)
                break

        matched_decl = False
        for pat in _REGEX_CLASS_PATTERNS:
            m = pat.match(line)
            if m:
                end_idx = _find_block_end(lines, idx, language)
                decls.append((SymbolKind.CLASS, m.group(1), idx + 1, end_idx + 1))
                matched_decl = True
                break
        if matched_decl:
            continue

        for pat in _REGEX_FUNC_PATTERNS:
            m = pat.match(line)
            if m:
                fname = m.group(1)
                if fname not in _CALL_KEYWORDS:
                    end_idx = _find_block_end(lines, idx, language)
                    decls.append((SymbolKind.FUNCTION, fname, idx + 1, end_idx + 1))
                break

        # Lightweight Express route detection for JS/TS
        if language in {"javascript", "typescript", "tsx"}:
            rm = _EXPRESS_ROUTE_RE.search(line)
            if rm:
                route_str = f"{rm.group(1).upper()} {rm.group(2)}"
                ep_qname = f"endpoint:{route_str}"
                ep_sym_id = make_symbol_id(rel_path, ep_qname)
                result.symbols.append(
                    SymbolEntry(
                        symbol_id=ep_sym_id,
                        name=route_str,
                        qualified_name=ep_qname,
                        kind=SymbolKind.ENDPOINT,
                        file_path=rel_path,
                        start_line=idx + 1,
                        end_line=idx + 1,
                        language=language,
                        route=route_str,
                    )
                )

    result.symbols.append(
        SymbolEntry(
            symbol_id=mod_sym_id,
            name=mod_qname.split(".")[-1],
            qualified_name=mod_qname,
            kind=SymbolKind.MODULE,
            file_path=rel_path,
            start_line=1,
            end_line=total_lines,
            language=language,
            imports=imports,
        )
    )

    seen_syms: set[str] = set()
    for kind, name, s_l, e_l in decls:
        qname = name
        sym_id = make_symbol_id(rel_path, qname)
        if sym_id in seen_syms:
            qname = f"{name}_L{s_l}"
            sym_id = make_symbol_id(rel_path, qname)
        seen_syms.add(sym_id)

        block_lines = lines[s_l - 1 : e_l]
        block_text = "\n".join(block_lines)
        calls: list[str] = []
        if kind in (SymbolKind.FUNCTION, SymbolKind.METHOD):
            seen_c: set[str] = set()
            for cm in _REGEX_CALL_RE.findall(block_text):
                cleaned = re.sub(r"^(this|self)\.", "", cm)
                if cleaned != name and cleaned not in _CALL_KEYWORDS and cleaned not in seen_c:
                    seen_c.add(cleaned)
                    calls.append(cleaned)

        result.symbols.append(
            SymbolEntry(
                symbol_id=sym_id,
                name=name,
                qualified_name=qname,
                kind=kind,
                file_path=rel_path,
                start_line=s_l,
                end_line=e_l,
                language=language,
                signature=lines[s_l - 1].strip(),
                calls=calls[:50],
            )
        )
        result.edges.append(
            GraphEdge(
                source_id=rel_path,
                target_id=sym_id,
                kind=GraphEdgeKind.DEFINES,
                source_file=rel_path,
                target_file=rel_path,
                line_number=s_l,
                resolved=True,
            )
        )

        windows = split_lines_with_overlap(block_lines, s_l, settings.chunk_max_chars, settings.chunk_overlap_chars)
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, kind.value)
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.CODE,
                    file_path=rel_path,
                    content=content,
                    summary=f"{kind.value} {qname} in {rel_path}",
                    start_line=ws,
                    end_line=we,
                    symbol_names=list(dict.fromkeys([name, qname])),
                    symbol_ids=[sym_id],
                    language=language,
                    metadata=dict(base_meta),
                )
            )

    if not decls:
        windows = split_lines_with_overlap(lines, 1, settings.chunk_max_chars, settings.chunk_overlap_chars)
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "module")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.CODE,
                    file_path=rel_path,
                    content=content,
                    summary=f"module {mod_qname} ({rel_path})",
                    start_line=ws,
                    end_line=we,
                    symbol_names=[mod_qname],
                    symbol_ids=[mod_sym_id],
                    language=language,
                    metadata=dict(base_meta),
                )
            )

    return result
