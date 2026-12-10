"""
Hardened ZIP archive upload & extraction module (Agent 1 — Partition 1).

Security defenses against common archive attacks:
1. Upload size cap (`settings.max_zip_upload_mb`): streams the uploaded file in
   64 KB chunks while counting bytes; aborts with HTTP 413 `PAYLOAD_TOO_LARGE`.
2. Zip-Slip / path traversal defense: rejects absolute paths, Windows drive
   letters (`C:`), `..` segments, and verifies every resolved target path is
   contained inside `dest` via `Path.resolve().is_relative_to(dest)`.
3. Symlink defense: inspects ZIP Unix mode bits `(external_attr >> 16) & 0o170000`
   and rejects any symlink entry (`0o120000`).
4. Zip-Bomb defense: enforces `max_extracted_files`, `max_extracted_size_mb`,
   and per-member compression ratio <= 100 both on ZIP headers AND using a live
   byte counter during streaming extraction (in case headers are spoofed).
5. Wrapper folder stripping: if all extracted content sits inside a single
   top-level directory (like GitHub's `repo-main/`), moves it up cleanly.
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import UploadFile

from app.api.errors import api_error
from app.config import settings
from app.schemas.rag import ErrorCode

STREAM_CHUNK_BYTES = 64 * 1024  # 64 KB streaming chunks
MAX_COMPRESSION_RATIO = 100.0
SYMLINK_MODE_MASK = 0o170000
SYMLINK_MODE_VALUE = 0o120000


def _validate_member_path(raw_name: str) -> str:
    """
    Validate and normalize a single ZIP member path.
    Raises HTTP 400 `INVALID_ZIP_ARCHIVE` on absolute paths, drive letters, or `..`.
    """
    if not raw_name or "\x00" in raw_name:
        raise api_error(400, ErrorCode.INVALID_ZIP_ARCHIVE, "ZIP archive contains an invalid entry name.")

    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/"):
        raise api_error(
            400,
            ErrorCode.INVALID_ZIP_ARCHIVE,
            f"ZIP archive contains an absolute path entry: {raw_name!r}",
        )

    parts = PurePosixPath(normalized).parts
    for part in parts:
        # Reject traversal segments (`..`) and Windows drive prefixes (`C:` or `D:foo`).
        if part == ".." or ":" in part:
            raise api_error(
                400,
                ErrorCode.INVALID_ZIP_ARCHIVE,
                f"ZIP archive contains an unsafe path entry: {raw_name!r}",
            )

    clean_parts = [p for p in parts if p not in ("", ".")]
    return "/".join(clean_parts)


def validate_zip_archive(zip_path: Path) -> None:
    """
    Pre-extraction security inspection of a ZIP archive's central directory (`infolist()`).

    Raises HTTP 400 `INVALID_ZIP_ARCHIVE` if the archive is corrupt or violates any
    safety policy (traversal, symlinks, file count, total size, or zip-bomb ratio).
    """
    max_files = settings.max_extracted_files
    max_uncompressed_bytes = settings.max_extracted_size_mb * 1024 * 1024

    try:
        zf = zipfile.ZipFile(zip_path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise api_error(
            400,
            ErrorCode.INVALID_ZIP_ARCHIVE,
            "Uploaded file is not a valid ZIP archive.",
        ) from exc

    with zf:
        infos = zf.infolist()
        if not infos:
            raise api_error(400, ErrorCode.INVALID_ZIP_ARCHIVE, "ZIP archive is empty.")

        if len(infos) > max_files:
            raise api_error(
                400,
                ErrorCode.INVALID_ZIP_ARCHIVE,
                f"ZIP archive contains {len(infos)} entries, exceeding the limit of {max_files}.",
            )

        total_uncompressed = 0
        for info in infos:
            # 1. Path traversal / absolute path / drive letter check
            _validate_member_path(info.filename)

            # 2. Symlink check using Unix file mode stored in upper 16 bits of external_attr
            unix_mode = (info.external_attr >> 16) & SYMLINK_MODE_MASK
            if unix_mode == SYMLINK_MODE_VALUE:
                raise api_error(
                    400,
                    ErrorCode.INVALID_ZIP_ARCHIVE,
                    f"ZIP archive contains a symbolic link entry, which is forbidden: {info.filename!r}",
                )

            # 3. Uncompressed total size check
            if info.file_size < 0:
                raise api_error(400, ErrorCode.INVALID_ZIP_ARCHIVE, "ZIP archive has invalid entry size.")
            total_uncompressed += info.file_size
            if total_uncompressed > max_uncompressed_bytes:
                raise api_error(
                    400,
                    ErrorCode.INVALID_ZIP_ARCHIVE,
                    f"ZIP archive uncompressed size exceeds limit of {settings.max_extracted_size_mb} MB.",
                )

            # 4. Zip-bomb compression ratio check (for non-empty file entries)
            if not info.is_dir() and info.file_size > 0:
                if info.compress_size <= 0 or (info.file_size / info.compress_size) > MAX_COMPRESSION_RATIO:
                    raise api_error(
                        400,
                        ErrorCode.INVALID_ZIP_ARCHIVE,
                        f"ZIP entry {info.filename!r} exceeds maximum allowed compression ratio ({int(MAX_COMPRESSION_RATIO)}x).",
                    )


def save_and_validate_upload_zip(upload_file: UploadFile, temp_zip_path: Path) -> int:
    """
    Stream a FastAPI `UploadFile` to `temp_zip_path` while enforcing `max_zip_upload_mb`,
    then run full `validate_zip_archive()` checks synchronously before queuing ingestion.

    Returns:
        Total uploaded size in bytes.
    """
    max_upload_bytes = settings.max_zip_upload_mb * 1024 * 1024
    temp_zip_path.parent.mkdir(parents=True, exist_ok=True)

    bytes_written = 0
    try:
        with temp_zip_path.open("wb") as out_fh:
            while True:
                chunk = upload_file.file.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                bytes_written += len(chunk)
                if bytes_written > max_upload_bytes:
                    raise api_error(
                        413,
                        ErrorCode.PAYLOAD_TOO_LARGE,
                        f"Uploaded ZIP exceeds maximum size of {settings.max_zip_upload_mb} MB.",
                    )
                out_fh.write(chunk)

        if bytes_written == 0:
            raise api_error(400, ErrorCode.INVALID_ZIP_ARCHIVE, "Uploaded ZIP file is empty.")

        # Validate structure, paths, symlinks, and zip-bomb thresholds before accepting.
        validate_zip_archive(temp_zip_path)
        return bytes_written
    except Exception:
        # Remove temporary upload file on any validation or size failure.
        if temp_zip_path.exists():
            temp_zip_path.unlink(missing_ok=True)
        raise


def extract_zip_archive(zip_path: Path, dest: Path) -> None:
    """
    Safely extract a validated ZIP archive member-by-member into `dest`.

    Enforces a running extracted-byte counter and containment checks for every
    target path. If all extracted files sit under a single top-level folder,
    flattens that wrapper folder into `dest`.
    """
    # Always re-validate before extracting (defense in depth).
    validate_zip_archive(zip_path)

    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    max_extracted_bytes = settings.max_extracted_size_mb * 1024 * 1024
    running_extracted_bytes = 0

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                clean_rel = _validate_member_path(info.filename)
                if not clean_rel:
                    continue

                # Skip macOS resource fork metadata folders commonly packed by Finder.
                first_segment = PurePosixPath(clean_rel).parts[0]
                if first_segment == "__MACOSX":
                    continue

                target = (dest_resolved / clean_rel).resolve()
                if not target.is_relative_to(dest_resolved):
                    raise api_error(
                        400,
                        ErrorCode.INVALID_ZIP_ARCHIVE,
                        f"ZIP entry escapes extraction directory: {info.filename!r}",
                    )

                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                member_written = 0
                with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
                    while True:
                        chunk = src_fh.read(STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        member_written += len(chunk)
                        running_extracted_bytes += len(chunk)

                        # Guard against spoofed ZIP headers declaring tiny sizes.
                        if running_extracted_bytes > max_extracted_bytes:
                            raise api_error(
                                400,
                                ErrorCode.INVALID_ZIP_ARCHIVE,
                                f"Extracted archive size exceeded limit of {settings.max_extracted_size_mb} MB.",
                            )
                        if info.compress_size > 0 and (member_written / info.compress_size) > MAX_COMPRESSION_RATIO:
                            raise api_error(
                                400,
                                ErrorCode.INVALID_ZIP_ARCHIVE,
                                f"ZIP entry {info.filename!r} exceeded compression ratio limit during extraction.",
                            )
                        dst_fh.write(chunk)
    except zipfile.BadZipFile as exc:
        raise api_error(
            400,
            ErrorCode.INVALID_ZIP_ARCHIVE,
            "ZIP archive is corrupted and could not be extracted.",
        ) from exc

    _strip_single_top_level_dir(dest_resolved)


def _strip_single_top_level_dir(dest: Path) -> None:
    """
    If `dest` contains exactly one item and it is a directory (e.g. `myrepo-main/`),
    move all of its children directly into `dest` and remove the empty wrapper folder.
    """
    entries = list(dest.iterdir())
    if len(entries) != 1 or not entries[0].is_dir():
        return

    wrapper = entries[0]
    # Rename wrapper temporarily in case one of its children has the exact same name as wrapper!
    temp_wrapper = dest / f"__codesense_unwrap_{wrapper.name}"
    wrapper.rename(temp_wrapper)
    try:
        for child in temp_wrapper.iterdir():
            shutil.move(str(child), str(dest / child.name))
    finally:
        temp_wrapper.rmdir()
