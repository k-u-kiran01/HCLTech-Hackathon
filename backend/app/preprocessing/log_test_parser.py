"""
Agent 2 — Log & Test Report parser (Partition 2).

Handles:
  - LOG files: error-block chunking (ERROR/FATAL/Exception/Traceback trigger + following
    stack/indented lines + ±2 context lines), extracting Python/Java/JS/Go stack frames
    into `metadata["stack_frames"]` and frame function names into `symbol_names`.
  - TEST_REPORT files: JUnit XML via `defusedxml.ElementTree` (one chunk per failing/erroring
    testcase with name, message, trace), plus JSON/text fallback for non-XML reports.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

from defusedxml import ElementTree as DefusedET

from app.config import settings
from app.core.storage import make_evidence_id, normalize_rel_path
from app.preprocessing import ParsedFile, read_text_safe, split_lines_with_overlap
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.repository import FailedFileRecord, FileCategory, FileManifestEntry

_ERROR_TRIGGER_RE = re.compile(
    r"(?:\b(?:ERROR|FATAL|CRITICAL|SEVERE|Exception|AssertionError|FAILED)\b|Traceback\s*\(most recent call last\)|[A-Za-z0-9_.]*Error:|panic:)"
)
_STACK_CONT_RE = re.compile(
    r"^(?:\s+|Caused by:|\.{3}\s+\d+\s+more|at\s+|File\s+\"|During handling of the above|The above exception)"
)

# Stack frame extractors
_PY_FRAME_RE = re.compile(r'File\s+"([^"]+)",\s+line\s+(\d+)(?:,\s+in\s+([A-Za-z0-9_<>.]+))?')
_JAVA_FRAME_RE = re.compile(r"\bat\s+([A-Za-z0-9_.$]+)\.([A-Za-z0-9_$<>]+)\(([^:()]+):(\d+)\)")
_JS_FRAME_RE = re.compile(r"(?:\bat\s+([A-Za-z0-9_.$<>]+)\s+\()?([A-Za-z0-9_./\\-]+\.(?:js|jsx|ts|tsx|mjs)):(\d+):(\d+)\)?")
_GO_FRAME_RE = re.compile(r"([A-Za-z0-9_./\\-]+\.go):(\d+)")


def extract_stack_frames(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Extract stack frames from logs/traces into structured dicts `{file, line, symbol}`
    plus a deduplicated list of symbol/function names.
    """
    frames: list[dict[str, Any]] = []
    symbols: list[str] = []
    seen_frames: set[tuple[str, int, str]] = set()
    seen_syms: set[str] = set()

    def add_frame(file_path: str, line_no: int, sym: str) -> None:
        cleaned_file = file_path.replace("\\", "/").strip()
        cleaned_sym = (sym or "").strip()
        key = (cleaned_file, line_no, cleaned_sym)
        if key not in seen_frames:
            seen_frames.add(key)
            frames.append({"file": cleaned_file, "line": line_no, "symbol": cleaned_sym or None})
        if cleaned_sym and cleaned_sym not in {"<module>", "<anonymous>", "anonymous"} and cleaned_sym not in seen_syms:
            seen_syms.add(cleaned_sym)
            symbols.append(cleaned_sym)

    for m in _PY_FRAME_RE.finditer(text):
        add_frame(m.group(1), int(m.group(2)), m.group(3) or "")

    for m in _JAVA_FRAME_RE.finditer(text):
        cls_short = m.group(1).split(".")[-1]
        method = m.group(2)
        add_frame(m.group(3), int(m.group(4)), f"{cls_short}.{method}")
        if method not in seen_syms:
            seen_syms.add(method)
            symbols.append(method)

    for m in _JS_FRAME_RE.finditer(text):
        fn = m.group(1) or ""
        add_frame(m.group(2), int(m.group(3)), fn)

    for m in _GO_FRAME_RE.finditer(text):
        add_frame(m.group(1), int(m.group(2)), "")

    return frames, symbols


def parse_log_or_test_file(repo_id: str, entry: FileManifestEntry, abs_path: Path) -> ParsedFile:
    """Parse a LOG or TEST_REPORT file into EvidenceObjects."""
    rel_path = normalize_rel_path(entry.relative_path)
    text, _ = read_text_safe(abs_path)
    if not text.strip():
        return ParsedFile()

    if entry.category == FileCategory.TEST_REPORT:
        ext = (entry.extension or PurePosixPath(rel_path).suffix).lower()
        if ext == ".xml" or text.lstrip().startswith("<"):
            return _parse_junit_xml(repo_id, rel_path, text, entry)
        if ext == ".json":
            return _parse_json_test_report(repo_id, rel_path, text)
        return _parse_log_text(repo_id, rel_path, text, modality=Modality.TEST_REPORT)

    return _parse_log_text(repo_id, rel_path, text, modality=Modality.LOG)


# ==============================================================================
# Log error-block parser
# ==============================================================================
def _parse_log_text(
    repo_id: str,
    rel_path: str,
    text: str,
    *,
    modality: Modality = Modality.LOG,
) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    n = len(lines)

    # Identify raw [start_idx, end_idx] (0-based inclusive) error spans with ±2 context lines
    raw_spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if _ERROR_TRIGGER_RE.search(lines[i]):
            start = max(0, i - 2)
            j = i + 1
            # Consume stack trace / indented continuation lines & trailing error line
            while j < n:
                line = lines[j]
                if not line.strip():
                    break
                if _STACK_CONT_RE.match(line) or _ERROR_TRIGGER_RE.search(line):
                    j += 1
                    continue
                # Include one trailing summary line right after Python traceback frames (e.g. ValueError: ...)
                if j > i + 1 and re.match(r"^[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)\b", line):
                    j += 1
                    continue
                break
            end = min(n - 1, j + 1)  # +2 context lines (j is first non-stack line, j+1 is second)
            raw_spans.append((start, end))
            i = max(i + 1, j)
        else:
            i += 1

    # Merge overlapping/adjacent spans
    merged: list[tuple[int, int]] = []
    for s, e in raw_spans:
        if merged and s <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    if merged:
        for block_idx, (s_idx, e_idx) in enumerate(merged):
            block_lines = lines[s_idx : e_idx + 1]
            windows = split_lines_with_overlap(
                block_lines,
                start_line=s_idx + 1,
                max_chars=settings.chunk_max_chars,
                overlap_chars=settings.chunk_overlap_chars,
            )
            for part_idx, (ws, we, content) in enumerate(windows):
                if not content.strip():
                    continue
                frames, sym_names = extract_stack_frames(content)
                meta: dict[str, object] = {"error_block": block_idx + 1}
                if frames:
                    meta["stack_frames"] = frames
                ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "log_err")
                result.evidence.append(
                    EvidenceObject(
                        evidence_id=ev_id,
                        repo_id=repo_id,
                        modality=modality,
                        file_path=rel_path,
                        content=content,
                        summary=f"Error block in {rel_path} (lines {ws}-{we})",
                        start_line=ws,
                        end_line=we,
                        symbol_names=sym_names,
                        metadata=meta,
                    )
                )
        return result

    # No error triggers found: emit regular windowed log chunks so file is still searchable
    windows = split_lines_with_overlap(lines, 1, settings.chunk_max_chars, settings.chunk_overlap_chars)
    for part_idx, (ws, we, content) in enumerate(windows):
        if not content.strip():
            continue
        frames, sym_names = extract_stack_frames(content)
        meta = {"stack_frames": frames} if frames else {}
        ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "log")
        result.evidence.append(
            EvidenceObject(
                evidence_id=ev_id,
                repo_id=repo_id,
                modality=modality,
                file_path=rel_path,
                content=content,
                summary=f"{rel_path} (lines {ws}-{we})",
                start_line=ws,
                end_line=we,
                symbol_names=sym_names,
                metadata=meta,
            )
        )
    return result


# ==============================================================================
# JUnit XML parser (defusedxml)
# ==============================================================================
def _locate_line_range(lines: list[str], needle: str) -> tuple[int, int]:
    """Find best 1-based line number matching `needle`, defaulting to (1, len(lines))."""
    if needle:
        for idx, line in enumerate(lines, start=1):
            if needle in line:
                return idx, min(len(lines), idx + 20)
    return 1, max(1, len(lines))


def _parse_junit_xml(
    repo_id: str,
    rel_path: str,
    text: str,
    entry: FileManifestEntry,
) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    try:
        root = DefusedET.fromstring(text.encode("utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        result.failures.append(
            FailedFileRecord(
                relative_path=rel_path,
                category=entry.category,
                stage="parsing",
                reason=f"JUnit XML parse failed: {exc}",
                fallback_applied=True,
            )
        )
        return _parse_log_text(repo_id, rel_path, text, modality=Modality.TEST_REPORT)

    testcases = list(root.iter("testcase"))
    failing_count = 0

    for tc_idx, tc in enumerate(testcases):
        failures = list(tc.findall("failure")) + list(tc.findall("error"))
        if not failures:
            continue
        failing_count += 1
        classname = tc.attrib.get("classname", "")
        tc_name = tc.attrib.get("name", f"testcase_{tc_idx}")
        full_name = f"{classname}.{tc_name}".strip(".")

        parts = [f"Testcase: {full_name}"]
        if tc.attrib.get("file"):
            parts.append(f"File: {tc.attrib['file']}")
        if tc.attrib.get("time"):
            parts.append(f"Duration: {tc.attrib['time']}s")

        for f_el in failures:
            kind_tag = f_el.tag.upper()
            f_type = f_el.attrib.get("type", "")
            f_msg = f_el.attrib.get("message", "")
            f_body = (f_el.text or "").strip()
            header = f"{kind_tag}" + (f" ({f_type})" if f_type else "") + (f": {f_msg}" if f_msg else "")
            parts.append(header)
            if f_body:
                parts.append(f_body)

        content = "\n".join(parts).strip()
        s_line, e_line = _locate_line_range(lines, f'name="{tc_name}"')
        frames, sym_names = extract_stack_frames(content)
        if tc_name and tc_name not in sym_names:
            sym_names.insert(0, tc_name)
        if classname:
            cls_leaf = classname.split(".")[-1]
            if cls_leaf and cls_leaf not in sym_names:
                sym_names.append(cls_leaf)

        meta: dict[str, object] = {
            "testcase": full_name,
            "outcome": failures[0].tag,
        }
        if frames:
            meta["stack_frames"] = frames

        # Split oversized tracebacks if needed
        c_lines = content.splitlines()
        windows = split_lines_with_overlap(c_lines, 1, settings.chunk_max_chars, settings.chunk_overlap_chars)
        for part_idx, (_ws, _we, chunk_text) in enumerate(windows):
            ev_id = make_evidence_id(rel_path, s_line, e_line, None, tc_idx * 10 + part_idx, "junit")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.TEST_REPORT,
                    file_path=rel_path,
                    content=chunk_text,
                    summary=f"Failing test {full_name} in {rel_path}",
                    start_line=s_line,
                    end_line=e_line,
                    symbol_names=sym_names,
                    metadata=meta,
                )
            )

    if failing_count == 0:
        # Emit summary chunk for passing test suite
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        summary_lines = [f"JUnit Test Report: {rel_path} (no failing testcases)"]
        for s in suites:
            sname = s.attrib.get("name", "suite")
            summary_lines.append(
                f"Suite {sname}: tests={s.attrib.get('tests', '?')}, "
                f"failures={s.attrib.get('failures', '0')}, errors={s.attrib.get('errors', '0')}, "
                f"skipped={s.attrib.get('skipped', '0')}"
            )
        ev_id = make_evidence_id(rel_path, 1, max(1, len(lines)), None, 0, "junit_summary")
        result.evidence.append(
            EvidenceObject(
                evidence_id=ev_id,
                repo_id=repo_id,
                modality=Modality.TEST_REPORT,
                file_path=rel_path,
                content="\n".join(summary_lines),
                summary=f"Test report summary ({rel_path}, 0 failures)",
                start_line=1,
                end_line=max(1, len(lines)),
            )
        )

    return result


def _parse_json_test_report(repo_id: str, rel_path: str, text: str) -> ParsedFile:
    """Parse common JSON test reports (pytest-json-report / generic), else fall back to log parser."""
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return _parse_log_text(repo_id, rel_path, text, modality=Modality.TEST_REPORT)

    result = ParsedFile()
    lines = text.splitlines()
    tests = data.get("tests") if isinstance(data, dict) else None
    if isinstance(tests, list):
        failing = [t for t in tests if isinstance(t, dict) and str(t.get("outcome", "")).lower() in {"failed", "error"}]
        for idx, t in enumerate(failing):
            nodeid = str(t.get("nodeid") or t.get("name") or f"test_{idx}")
            call_info = t.get("call") if isinstance(t.get("call"), dict) else {}
            longrepr = str(call_info.get("longrepr") or t.get("message") or "")
            content = f"Test: {nodeid}\nOutcome: {t.get('outcome')}\n{longrepr}".strip()
            frames, sym_names = extract_stack_frames(content)
            leaf = nodeid.split("::")[-1]
            if leaf and leaf not in sym_names:
                sym_names.insert(0, leaf)
            s_line, e_line = _locate_line_range(lines, nodeid)
            ev_id = make_evidence_id(rel_path, s_line, e_line, None, idx, "json_test")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.TEST_REPORT,
                    file_path=rel_path,
                    content=content[: settings.chunk_max_chars],
                    summary=f"Failing test {nodeid} in {rel_path}",
                    start_line=s_line,
                    end_line=e_line,
                    symbol_names=sym_names,
                    metadata={"testcase": nodeid, "stack_frames": frames} if frames else {"testcase": nodeid},
                )
            )
        if result.evidence:
            return result

    return _parse_log_text(repo_id, rel_path, text, modality=Modality.TEST_REPORT)
