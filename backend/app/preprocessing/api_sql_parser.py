"""
Agent 2 — API Specification (OpenAPI/Swagger) & SQL Schema parser (Partition 2).

Handles:
  - API_SPEC: OpenAPI 3.x / Swagger 2.x YAML or JSON -> one chunk per `METHOD path`
    with summary, parameters, requestBody/responses schemas -> ENDPOINT symbols (`route`).
  - SQL_SCHEMA: `CREATE TABLE` statements via sqlparse + regex -> one chunk per table
    with columns, PK/FK metadata -> TABLE symbols and `REFERENCES_TABLE` edges for FKs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

import sqlparse
import yaml

from app.config import settings
from app.core.storage import make_evidence_id, make_symbol_id, normalize_rel_path
from app.preprocessing import ParsedFile, read_text_safe, split_lines_with_overlap
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.graph import GraphEdge, GraphEdgeKind, SymbolEntry, SymbolKind
from app.schemas.repository import FailedFileRecord, FileCategory, FileManifestEntry

_OPENAPI_METHODS = ("get", "post", "put", "patch", "delete", "options", "head", "trace")
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"'\[\]A-Za-z0-9_.]+)",
    re.I,
)
_FK_REFERENCES_RE = re.compile(
    r"\bREFERENCES\s+([`\"'\[\]A-Za-z0-9_.]+)(?:\s*\(([^)]+)\))?",
    re.I,
)
_PK_RE = re.compile(r"\bPRIMARY\s+KEY\b", re.I)


def parse_api_or_sql_file(repo_id: str, entry: FileManifestEntry, abs_path: Path) -> ParsedFile:
    """Parse an API_SPEC (OpenAPI/Swagger) or SQL_SCHEMA (.sql) file."""
    rel_path = normalize_rel_path(entry.relative_path)
    text, _ = read_text_safe(abs_path)
    if not text.strip():
        return ParsedFile()

    if entry.category == FileCategory.SQL_SCHEMA:
        return _parse_sql(repo_id, rel_path, text)
    return _parse_openapi(repo_id, rel_path, text, entry)


# ==============================================================================
# OpenAPI / Swagger parser
# ==============================================================================
def _find_spec_line_span(lines: list[str], path_str: str, method: str) -> tuple[int, int]:
    """Find approximate 1-based (start_line, end_line) of an endpoint inside the spec text."""
    path_line: Optional[int] = None
    for idx, line in enumerate(lines, start=1):
        if path_str in line and (":" in line):
            path_line = idx
            break
    if path_line is None:
        return 1, max(1, len(lines))

    # Search forward from path_line for the method key
    method_re = re.compile(rf'^\s*["\']?{re.escape(method)}["\']?\s*:', re.I)
    m_line = path_line
    for idx in range(path_line, min(len(lines), path_line + 120) + 1):
        if method_re.match(lines[idx - 1]):
            m_line = idx
            break
    end_line = min(len(lines), m_line + 30)
    return m_line, max(m_line, end_line)


def _summarize_schema_obj(obj: Any, depth: int = 0) -> str:
    if depth > 2 or not isinstance(obj, dict):
        return ""
    if "$ref" in obj:
        return str(obj["$ref"]).split("/")[-1]
    t = obj.get("type", "")
    if t == "array" and isinstance(obj.get("items"), dict):
        return f"array<{_summarize_schema_obj(obj['items'], depth + 1)}>"
    props = obj.get("properties")
    if isinstance(props, dict) and props:
        keys = list(props.keys())[:12]
        return f"object{{{', '.join(str(k) for k in keys)}}}"
    return str(t)


def _parse_openapi(
    repo_id: str,
    rel_path: str,
    text: str,
    entry: FileManifestEntry,
) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()

    try:
        if rel_path.lower().endswith(".json"):
            spec = json.loads(text)
        else:
            spec = yaml.safe_load(text)
    except Exception as exc:  # noqa: BLE001
        result.failures.append(
            FailedFileRecord(
                relative_path=rel_path,
                category=entry.category,
                stage="parsing",
                reason=f"OpenAPI/Swagger parse failed: {exc}",
                fallback_applied=True,
            )
        )
        return _fallback_api_chunks(repo_id, rel_path, lines)

    if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
        return _fallback_api_chunks(repo_id, rel_path, lines)

    info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
    api_title = str(info.get("title") or rel_path)
    api_version = str(info.get("version") or "")
    base_path = str(spec.get("basePath") or "").rstrip("/")

    # Emit endpoints
    paths_dict: dict[str, Any] = spec["paths"]
    for raw_path, path_item in paths_dict.items():
        if not isinstance(path_item, dict):
            continue
        full_path = f"{base_path}{raw_path}" if base_path and not raw_path.startswith(base_path) else str(raw_path)
        if not full_path.startswith("/"):
            full_path = "/" + full_path

        path_params = path_item.get("parameters") if isinstance(path_item.get("parameters"), list) else []

        for method in _OPENAPI_METHODS:
            op = path_item.get(method)
            if not isinstance(op, dict):
                continue

            route_str = f"{method.upper()} {full_path}"
            op_id = str(op.get("operationId") or "").strip()
            op_summary = str(op.get("summary") or "").strip()
            op_desc = str(op.get("description") or "").strip()
            tags = [str(t) for t in op.get("tags", [])] if isinstance(op.get("tags"), list) else []

            # Format parameters
            params = path_params + (op.get("parameters") if isinstance(op.get("parameters"), list) else [])
            param_strs: list[str] = []
            for p in params:
                if isinstance(p, dict):
                    pname = p.get("name", "?")
                    pin = p.get("in", "")
                    req = " (required)" if p.get("required") else ""
                    pschema = _summarize_schema_obj(p.get("schema")) or str(p.get("type") or "")
                    param_strs.append(f"{pname} [{pin}]{req}: {pschema}".strip(": "))

            # Format requestBody (OpenAPI 3)
            req_body_str = ""
            rb = op.get("requestBody")
            if isinstance(rb, dict) and isinstance(rb.get("content"), dict):
                body_parts: list[str] = []
                for ctype, cval in rb["content"].items():
                    if isinstance(cval, dict):
                        sdesc = _summarize_schema_obj(cval.get("schema"))
                        body_parts.append(f"{ctype} ({sdesc})" if sdesc else ctype)
                req_body_str = ", ".join(body_parts)

            # Format responses
            resp_strs: list[str] = []
            responses = op.get("responses")
            if isinstance(responses, dict):
                for code, rval in responses.items():
                    if isinstance(rval, dict):
                        rdesc = str(rval.get("description") or "").strip()
                        rschema = ""
                        if isinstance(rval.get("content"), dict):
                            for _ct, cv in rval["content"].items():
                                if isinstance(cv, dict):
                                    rschema = _summarize_schema_obj(cv.get("schema"))
                                    if rschema:
                                        break
                        elif isinstance(rval.get("schema"), dict):
                            rschema = _summarize_schema_obj(rval["schema"])
                        line = f"{code}: {rdesc}" + (f" [{rschema}]" if rschema else "")
                        resp_strs.append(line.strip())

            content_lines = [f"Endpoint: {route_str}"]
            if api_title:
                content_lines.append(f"API: {api_title} {api_version}".strip())
            if op_id:
                content_lines.append(f"OperationId: {op_id}")
            if tags:
                content_lines.append(f"Tags: {', '.join(tags)}")
            if op_summary:
                content_lines.append(f"Summary: {op_summary}")
            if op_desc:
                content_lines.append(f"Description: {op_desc}")
            if param_strs:
                content_lines.append("Parameters:\n  - " + "\n  - ".join(param_strs))
            if req_body_str:
                content_lines.append(f"RequestBody: {req_body_str}")
            if resp_strs:
                content_lines.append("Responses:\n  - " + "\n  - ".join(resp_strs))

            content = "\n".join(content_lines)
            s_line, e_line = _find_spec_line_span(lines, str(raw_path), method)

            qname = f"openapi:{route_str}"
            sym_id = make_symbol_id(rel_path, qname)
            result.symbols.append(
                SymbolEntry(
                    symbol_id=sym_id,
                    name=route_str,
                    qualified_name=qname,
                    kind=SymbolKind.ENDPOINT,
                    file_path=rel_path,
                    start_line=s_line,
                    end_line=e_line,
                    signature=route_str,
                    docstring=op_summary or op_desc or None,
                    route=route_str,
                )
            )

            sym_names = [route_str] + ([op_id] if op_id else [])
            ev_id = make_evidence_id(rel_path, s_line, e_line, None, 0, f"api:{route_str}")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.API_SPEC,
                    file_path=rel_path,
                    content=content[: settings.chunk_max_chars],
                    summary=f"{route_str}" + (f" — {op_summary}" if op_summary else ""),
                    start_line=s_line,
                    end_line=e_line,
                    symbol_names=sym_names,
                    symbol_ids=[sym_id],
                    metadata={"route": route_str, "operation_id": op_id, "tags": tags},
                )
            )

    if not result.evidence:
        return _fallback_api_chunks(repo_id, rel_path, lines)

    return result


def _fallback_api_chunks(repo_id: str, rel_path: str, lines: list[str]) -> ParsedFile:
    result = ParsedFile()
    for part_idx, (ws, we, content) in enumerate(
        split_lines_with_overlap(lines, 1, settings.chunk_max_chars, settings.chunk_overlap_chars)
    ):
        if not content.strip():
            continue
        ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "api")
        result.evidence.append(
            EvidenceObject(
                evidence_id=ev_id,
                repo_id=repo_id,
                modality=Modality.API_SPEC,
                file_path=rel_path,
                content=content,
                summary=f"API spec {rel_path} (lines {ws}-{we})",
                start_line=ws,
                end_line=we,
            )
        )
    return result


# ==============================================================================
# SQL Schema parser
# ==============================================================================
def _clean_sql_ident(raw: str) -> str:
    cleaned = raw.strip().strip('`"\'[]')
    # Strip schema qualifier (e.g. public.users -> users)
    if "." in cleaned:
        cleaned = cleaned.split(".")[-1].strip('`"\'[]')
    return cleaned


def _extract_sql_columns_and_keys(stmt_text: str) -> tuple[list[str], list[str], list[str]]:
    """Extract column names, primary key info, and FK target table names from a CREATE TABLE body."""
    columns: list[str] = []
    pk_cols: list[str] = []
    fk_tables: list[str] = []

    open_idx = stmt_text.find("(")
    close_idx = stmt_text.rfind(")")
    body = stmt_text[open_idx + 1 : close_idx] if open_idx != -1 and close_idx > open_idx else stmt_text

    # Find all REFERENCES targets
    for m in _FK_REFERENCES_RE.finditer(body):
        target = _clean_sql_ident(m.group(1))
        if target and target not in fk_tables:
            fk_tables.append(target)

    # Line-level heuristic for columns and PKs
    skip_starts = ("PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "CONSTRAINT", "INDEX", "KEY", ")")
    for raw_line in body.splitlines():
        line = raw_line.strip().rstrip(",")
        if not line or line.startswith("--") or line.startswith("/*"):
            continue
        upper = line.upper()
        if upper.startswith("PRIMARY KEY"):
            m = re.search(r"\(([^)]+)\)", line)
            if m:
                for c in m.group(1).split(","):
                    pk_cols.append(_clean_sql_ident(c))
            continue
        if any(upper.startswith(kw + " ") or upper.startswith(kw + "(") for kw in skip_starts):
            continue
        first_tok = line.split()[0]
        col = _clean_sql_ident(first_tok)
        if col and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", col):
            columns.append(col)
            if _PK_RE.search(line):
                pk_cols.append(col)

    return columns, list(dict.fromkeys(pk_cols)), fk_tables


def _parse_sql(repo_id: str, rel_path: str, text: str) -> ParsedFile:
    result = ParsedFile()
    statements = sqlparse.split(text)

    cursor = 0
    table_count = 0
    for stmt_raw in statements:
        stmt = stmt_raw.strip()
        if not stmt:
            continue

        # Locate exact 1-based line span in original text
        pos = text.find(stmt, cursor)
        if pos == -1:
            pos = cursor
        start_line = text.count("\n", 0, pos) + 1
        end_pos = pos + len(stmt)
        end_line = text.count("\n", 0, end_pos) + 1
        cursor = end_pos

        m = _CREATE_TABLE_RE.search(stmt)
        if not m:
            continue

        table_count += 1
        table_name = _clean_sql_ident(m.group(1))
        columns, pk_cols, fk_tables = _extract_sql_columns_and_keys(stmt)

        qname = f"table:{table_name}"
        sym_id = make_symbol_id(rel_path, qname)
        result.symbols.append(
            SymbolEntry(
                symbol_id=sym_id,
                name=table_name,
                qualified_name=qname,
                kind=SymbolKind.TABLE,
                file_path=rel_path,
                start_line=start_line,
                end_line=end_line,
                language="sql",
                signature=f"CREATE TABLE {table_name} ({', '.join(columns[:12])})",
            )
        )
        result.edges.append(
            GraphEdge(
                source_id=rel_path,
                target_id=sym_id,
                kind=GraphEdgeKind.DEFINES,
                source_file=rel_path,
                target_file=rel_path,
                line_number=start_line,
                resolved=True,
            )
        )
        for fk_target in fk_tables:
            result.edges.append(
                GraphEdge(
                    source_id=sym_id,
                    target_id=f"unresolved::table:{fk_target}",
                    kind=GraphEdgeKind.REFERENCES_TABLE,
                    source_file=rel_path,
                    line_number=start_line,
                    resolved=False,
                )
            )

        meta: dict[str, object] = {
            "table_name": table_name,
            "columns": columns,
            "primary_keys": pk_cols,
            "foreign_key_tables": fk_tables,
        }
        stmt_lines = stmt.splitlines()
        windows = split_lines_with_overlap(
            stmt_lines,
            start_line=start_line,
            max_chars=settings.chunk_max_chars,
            overlap_chars=settings.chunk_overlap_chars,
        )
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "sql_table")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.SQL_SCHEMA,
                    file_path=rel_path,
                    content=content,
                    summary=f"SQL table {table_name} ({rel_path})",
                    start_line=ws,
                    end_line=we,
                    symbol_names=[table_name],
                    symbol_ids=[sym_id],
                    language="sql",
                    metadata=meta,
                )
            )

    if table_count == 0:
        # No CREATE TABLE found: emit windowed SQL chunks
        lines = text.splitlines()
        for part_idx, (ws, we, content) in enumerate(
            split_lines_with_overlap(lines, 1, settings.chunk_max_chars, settings.chunk_overlap_chars)
        ):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "sql")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.SQL_SCHEMA,
                    file_path=rel_path,
                    content=content,
                    summary=f"SQL {rel_path} (lines {ws}-{we})",
                    start_line=ws,
                    end_line=we,
                    language="sql",
                )
            )

    return result
