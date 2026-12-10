"""
Agent 2 — Documentation, Config & PDF parser (Partition 2).

Handles:
  - Markdown / RST: split by headings, preserving heading breadcrumb in `summary`,
    extracting local image references (`![..](path)`, `<img src>`, `.. image::`) into `metadata["image_refs"]`.
  - Plain text (`.txt`, Dockerfile, Makefile, etc.): paragraph windows with line ranges.
  - Config files (`CONFIG`): whole-file chunk if within budget, else top-level-key chunks.
  - PDF (`pymupdf` / `fitz`): per-page text chunks (`page_number`, capped at `max_pdf_pages_per_file`);
    image-heavy pages (< 200 chars of text AND image area > 30%) are rendered at 150 dpi into
    `artifacts/pdf_pages/<pdf_stem>_p<N>.png` and queued as `VisualCandidate`s for `visual_parser`.
"""

from __future__ import annotations

import logging
import posixpath
import re
from pathlib import Path, PurePosixPath
from typing import Optional

from app.config import settings
from app.core.storage import UnsafePathError, make_evidence_id, normalize_rel_path
from app.preprocessing import (
    ParsedFile,
    VisualCandidate,
    read_text_safe,
    split_lines_with_overlap,
)
from app.schemas.evidence import EvidenceObject, Modality
from app.schemas.repository import FailedFileRecord, FileCategory, FileManifestEntry

logger = logging.getLogger(__name__)

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
_HTML_IMG_RE = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_RST_IMAGE_RE = re.compile(r"^\s*\.\.\s+(?:image|figure)::\s+(\S+)", re.I)
_RST_UNDERLINE_RE = re.compile(r"^([=\-~^\"+#*`'])\1{2,}\s*$")
_YAML_TOP_KEY_RE = re.compile(r"^([A-Za-z0-9_.\-\"/]+)\s*:")
_TOML_INI_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_JSON_TOP_KEY_RE = re.compile(r'^\s{1,4}"([^"]+)"\s*:')


def parse_doc_file(repo_id: str, entry: FileManifestEntry, abs_path: Path) -> ParsedFile:
    """Dispatch DOCUMENTATION, CONFIG, and PDF files to their specialized parsers."""
    rel_path = normalize_rel_path(entry.relative_path)
    if abs_path.is_symlink():
        raise ValueError(f"Refusing to follow symlink: {rel_path}")

    if entry.category == FileCategory.PDF:
        return _parse_pdf(repo_id, rel_path, entry, abs_path)

    text, _ = read_text_safe(abs_path)
    if not text.strip():
        return ParsedFile()

    if entry.category == FileCategory.CONFIG:
        return _parse_config(repo_id, rel_path, text, entry.extension)

    ext = (entry.extension or PurePosixPath(rel_path).suffix).lower()
    if ext in {".md", ".markdown"}:
        return _parse_markdown(repo_id, rel_path, text)
    if ext == ".rst":
        return _parse_rst(repo_id, rel_path, text)
    return _parse_plain_text(repo_id, rel_path, text)


# ==============================================================================
# Image reference extraction (shared by Markdown & RST)
# ==============================================================================
def _resolve_doc_image_ref(doc_rel_path: str, raw_ref: str) -> Optional[str]:
    """Resolve a relative image path from a doc into a repo-relative POSIX path, skipping URLs."""
    ref = raw_ref.strip().split("#", 1)[0].split("?", 1)[0].strip()
    if not ref or ref.startswith(("http://", "https://", "data:", "mailto:", "//")):
        return None
    if ref.startswith("/"):
        candidate = ref.lstrip("/")
    else:
        doc_dir = posixpath.dirname(doc_rel_path)
        candidate = posixpath.normpath(posixpath.join(doc_dir, ref)) if doc_dir else posixpath.normpath(ref)
    try:
        return normalize_rel_path(candidate)
    except UnsafePathError:
        return None


def _extract_image_refs(doc_rel_path: str, text: str) -> list[str]:
    refs: list[str] = []
    seen: set[str] = set()
    for pat in (_MD_IMAGE_RE, _HTML_IMG_RE):
        for match in pat.findall(text):
            resolved = _resolve_doc_image_ref(doc_rel_path, match)
            if resolved and resolved not in seen:
                seen.add(resolved)
                refs.append(resolved)
    for line in text.splitlines():
        m = _RST_IMAGE_RE.match(line)
        if m:
            resolved = _resolve_doc_image_ref(doc_rel_path, m.group(1))
            if resolved and resolved not in seen:
                seen.add(resolved)
                refs.append(resolved)
    return refs


# ==============================================================================
# Markdown parser
# ==============================================================================
def _parse_markdown(repo_id: str, rel_path: str, text: str) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    sections: list[tuple[str, int, list[str]]] = []  # (heading_path, start_line, lines)

    heading_stack: list[tuple[int, str]] = []
    cur_heading = rel_path
    cur_start = 1
    cur_lines: list[str] = []
    in_fence = False

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            cur_lines.append(line)
            continue

        if not in_fence:
            m = _MD_HEADING_RE.match(line)
            if m:
                if cur_lines and any(l.strip() for l in cur_lines):
                    sections.append((cur_heading, cur_start, cur_lines))
                level = len(m.group(1))
                title = m.group(2).strip()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, title))
                cur_heading = " > ".join(h for _, h in heading_stack)
                cur_start = idx
                cur_lines = [line]
                continue

        cur_lines.append(line)

    if cur_lines and any(l.strip() for l in cur_lines):
        sections.append((cur_heading, cur_start, cur_lines))

    for sec_heading, sec_start, sec_lines in sections:
        windows = split_lines_with_overlap(
            sec_lines,
            start_line=sec_start,
            max_chars=settings.chunk_max_chars,
            overlap_chars=settings.chunk_overlap_chars,
        )
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            img_refs = _extract_image_refs(rel_path, content)
            meta: dict[str, object] = {"heading_path": sec_heading}
            if img_refs:
                meta["image_refs"] = img_refs
            summary = sec_heading if len(windows) == 1 else f"{sec_heading} (part {part_idx + 1}/{len(windows)})"
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "doc")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.DOCUMENTATION,
                    file_path=rel_path,
                    content=content,
                    summary=summary,
                    start_line=ws,
                    end_line=we,
                    metadata=meta,
                )
            )

    return result


# ==============================================================================
# reStructuredText parser
# ==============================================================================
def _parse_rst(repo_id: str, rel_path: str, text: str) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    sections: list[tuple[str, int, list[str]]] = []

    char_levels: dict[str, int] = {}
    heading_stack: list[tuple[int, str]] = []
    cur_heading = rel_path
    cur_start = 1
    cur_lines: list[str] = []

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        # Detect RST heading: non-empty title followed by underline of same or greater length
        if (
            i + 1 < n
            and line.strip()
            and not line.startswith(" ")
            and _RST_UNDERLINE_RE.match(lines[i + 1])
            and len(lines[i + 1].strip()) >= len(line.strip())
        ):
            if cur_lines and any(l.strip() for l in cur_lines):
                sections.append((cur_heading, cur_start, cur_lines))
            ch = lines[i + 1].strip()[0]
            if ch not in char_levels:
                char_levels[ch] = len(char_levels) + 1
            level = char_levels[ch]
            title = line.strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            cur_heading = " > ".join(h for _, h in heading_stack)
            cur_start = i + 1
            cur_lines = [line, lines[i + 1]]
            i += 2
            continue
        cur_lines.append(line)
        i += 1

    if cur_lines and any(l.strip() for l in cur_lines):
        sections.append((cur_heading, cur_start, cur_lines))

    for sec_heading, sec_start, sec_lines in sections:
        windows = split_lines_with_overlap(
            sec_lines,
            start_line=sec_start,
            max_chars=settings.chunk_max_chars,
            overlap_chars=settings.chunk_overlap_chars,
        )
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            img_refs = _extract_image_refs(rel_path, content)
            meta: dict[str, object] = {"heading_path": sec_heading}
            if img_refs:
                meta["image_refs"] = img_refs
            summary = sec_heading if len(windows) == 1 else f"{sec_heading} (part {part_idx + 1}/{len(windows)})"
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "doc")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.DOCUMENTATION,
                    file_path=rel_path,
                    content=content,
                    summary=summary,
                    start_line=ws,
                    end_line=we,
                    metadata=meta,
                )
            )
    return result


# ==============================================================================
# Plain text parser (paragraph windows)
# ==============================================================================
def _parse_plain_text(repo_id: str, rel_path: str, text: str) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()

    # Group into paragraphs separated by blank lines
    paragraphs: list[tuple[int, int, list[str]]] = []
    cur_start: Optional[int] = None
    cur_buf: list[str] = []
    for idx, line in enumerate(lines, start=1):
        if line.strip():
            if cur_start is None:
                cur_start = idx
            cur_buf.append(line)
        else:
            if cur_buf and cur_start is not None:
                paragraphs.append((cur_start, idx - 1, cur_buf))
                cur_start = None
                cur_buf = []
    if cur_buf and cur_start is not None:
        paragraphs.append((cur_start, len(lines), cur_buf))

    # Merge paragraphs into windows up to chunk_max_chars
    max_chars = settings.chunk_max_chars
    part_counter = 0
    win_start: Optional[int] = None
    win_end: int = 1
    win_lines: list[str] = []

    def flush() -> None:
        nonlocal part_counter, win_start, win_lines
        if not win_lines or win_start is None:
            return
        content = "\n".join(win_lines).strip()
        if content:
            img_refs = _extract_image_refs(rel_path, content)
            meta: dict[str, object] = {}
            if img_refs:
                meta["image_refs"] = img_refs
            ev_id = make_evidence_id(rel_path, win_start, win_end, None, part_counter, "text")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.DOCUMENTATION,
                    file_path=rel_path,
                    content=content,
                    summary=f"{rel_path} (lines {win_start}-{win_end})",
                    start_line=win_start,
                    end_line=win_end,
                    metadata=meta,
                )
            )
            part_counter += 1
        win_start = None
        win_lines = []

    for p_start, p_end, p_lines in paragraphs:
        p_text = "\n".join(p_lines)
        if len(p_text) > max_chars:
            flush()
            for sub_idx, (ws, we, content) in enumerate(
                split_lines_with_overlap(p_lines, p_start, max_chars, settings.chunk_overlap_chars)
            ):
                if not content.strip():
                    continue
                ev_id = make_evidence_id(rel_path, ws, we, None, sub_idx, "text")
                result.evidence.append(
                    EvidenceObject(
                        evidence_id=ev_id,
                        repo_id=repo_id,
                        modality=Modality.DOCUMENTATION,
                        file_path=rel_path,
                        content=content,
                        summary=f"{rel_path} (lines {ws}-{we})",
                        start_line=ws,
                        end_line=we,
                    )
                )
            continue

        projected = len("\n".join(win_lines)) + len(p_text) + (2 if win_lines else 0)
        if win_lines and projected > max_chars:
            flush()
        if win_start is None:
            win_start = p_start
        elif win_lines:
            win_lines.append("")
        win_lines.extend(p_lines)
        win_end = p_end

    flush()
    return result


# ==============================================================================
# Config parser (whole-file or top-level-key chunks)
# ==============================================================================
def _parse_config(repo_id: str, rel_path: str, text: str, ext: str) -> ParsedFile:
    result = ParsedFile()
    lines = text.splitlines()
    if len(text) <= settings.chunk_max_chars:
        ev_id = make_evidence_id(rel_path, 1, max(1, len(lines)), None, 0, "config")
        result.evidence.append(
            EvidenceObject(
                evidence_id=ev_id,
                repo_id=repo_id,
                modality=Modality.CONFIG,
                file_path=rel_path,
                content=text,
                summary=f"config {rel_path}",
                start_line=1,
                end_line=max(1, len(lines)),
            )
        )
        return result

    ext_low = (ext or PurePosixPath(rel_path).suffix).lower()
    sections: list[tuple[str, int, list[str]]] = []
    cur_key = rel_path
    cur_start = 1
    cur_lines: list[str] = []

    for idx, line in enumerate(lines, start=1):
        new_key: Optional[str] = None
        if ext_low in {".yaml", ".yml"}:
            if line and not line[0].isspace() and not line.startswith("#"):
                m = _YAML_TOP_KEY_RE.match(line)
                if m:
                    new_key = m.group(1)
        elif ext_low in {".toml", ".ini", ".cfg"}:
            m = _TOML_INI_SECTION_RE.match(line)
            if m:
                new_key = m.group(1).strip()
        elif ext_low == ".json":
            m = _JSON_TOP_KEY_RE.match(line)
            if m:
                new_key = m.group(1)

        if new_key:
            if cur_lines and any(l.strip() for l in cur_lines):
                sections.append((cur_key, cur_start, cur_lines))
            cur_key = f"{rel_path} [{new_key}]"
            cur_start = idx
            cur_lines = [line]
        else:
            cur_lines.append(line)

    if cur_lines and any(l.strip() for l in cur_lines):
        sections.append((cur_key, cur_start, cur_lines))

    for sec_key, sec_start, sec_lines in sections:
        windows = split_lines_with_overlap(sec_lines, sec_start, settings.chunk_max_chars, settings.chunk_overlap_chars)
        for part_idx, (ws, we, content) in enumerate(windows):
            if not content.strip():
                continue
            ev_id = make_evidence_id(rel_path, ws, we, None, part_idx, "config")
            result.evidence.append(
                EvidenceObject(
                    evidence_id=ev_id,
                    repo_id=repo_id,
                    modality=Modality.CONFIG,
                    file_path=rel_path,
                    content=content,
                    summary=sec_key if len(windows) == 1 else f"{sec_key} (part {part_idx + 1}/{len(windows)})",
                    start_line=ws,
                    end_line=we,
                )
            )
    return result


# ==============================================================================
# PDF parser (PyMuPDF / fitz)
# ==============================================================================
def _parse_pdf(repo_id: str, rel_path: str, entry: FileManifestEntry, abs_path: Path) -> ParsedFile:
    try:
        import pymupdf as fitz  # type: ignore[import-untyped]
    except ImportError:
        import fitz  # type: ignore[import-untyped]

    result = ParsedFile()
    pdf_stem = PurePosixPath(rel_path).stem
    pdf_pages_dir = settings.repo_artifacts_dir(repo_id) / "pdf_pages"

    with fitz.open(str(abs_path)) as doc:
        total_pages = len(doc)
        cap = min(total_pages, settings.max_pdf_pages_per_file)
        truncated = total_pages > cap

        for idx in range(cap):
            page_num = idx + 1
            page = doc.load_page(idx)
            raw_text = (page.get_text("text") or "").strip()

            # Compute fraction of page area covered by embedded images
            page_rect = page.rect
            page_area = max(1.0, float(page_rect.get_area()))
            img_area = 0.0
            try:
                for info in page.get_image_info(xrefs=False):
                    bbox = info.get("bbox")
                    if bbox and len(bbox) == 4:
                        rect = fitz.Rect(bbox) & page_rect
                        if not rect.is_empty:
                            img_area += float(rect.get_area())
            except Exception:  # noqa: BLE001
                img_area = 0.0
            image_ratio = min(1.0, img_area / page_area)

            if raw_text:
                lines = raw_text.splitlines()
                windows = split_lines_with_overlap(
                    lines,
                    start_line=1,
                    max_chars=settings.chunk_max_chars,
                    overlap_chars=settings.chunk_overlap_chars,
                )
                for part_idx, (_ws, _we, content) in enumerate(windows):
                    if not content.strip():
                        continue
                    ev_id = make_evidence_id(rel_path, None, None, page_num, part_idx, "pdf")
                    meta: dict[str, object] = {"total_pages": total_pages, "image_area_ratio": round(image_ratio, 3)}
                    if truncated:
                        meta["truncated_to_pages"] = cap
                    result.evidence.append(
                        EvidenceObject(
                            evidence_id=ev_id,
                            repo_id=repo_id,
                            modality=Modality.PDF,
                            file_path=rel_path,
                            content=content,
                            summary=f"{rel_path} (page {page_num}/{total_pages})",
                            page_number=page_num,
                            artifact_ref=rel_path,
                            artifact_root="source",
                            metadata=meta,
                        )
                    )

            # Queue scanned / diagram-heavy pages for Phase 2 Gemini vision parsing
            if len(raw_text) < 200 and image_ratio > 0.30:
                try:
                    pdf_pages_dir.mkdir(parents=True, exist_ok=True)
                    img_filename = f"{pdf_stem}_p{page_num}.png"
                    out_path = pdf_pages_dir / img_filename
                    mat = fitz.Matrix(150.0 / 72.0, 150.0 / 72.0)
                    pix = page.get_pixmap(matrix=mat)
                    pix.save(str(out_path))
                    artifact_rel = normalize_rel_path(f"pdf_pages/{img_filename}")
                    result.visual_candidates.append(
                        VisualCandidate(
                            file_path=rel_path,
                            artifact_ref=artifact_rel,
                            artifact_root="artifacts",
                            page_number=page_num,
                            source_category=FileCategory.PDF,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to render PDF page %s p%d: %s", rel_path, page_num, exc)
                    result.failures.append(
                        FailedFileRecord(
                            relative_path=rel_path,
                            category=entry.category,
                            stage="pdf_render",
                            reason=f"Page {page_num} render failed: {exc}",
                            fallback_applied=bool(raw_text),
                        )
                    )

    return result
