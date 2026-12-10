"""
SHARED CONTRACT (owner: Integration Lead) — file discovery filters, classification and language detection.

Used by Agent 1 (manifest builder) and Agent 2 (parser dispatch + dev CLI) so both agree on categories.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath
from typing import Optional

from app.schemas.repository import FileCategory

SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", ".nuxt", "target",
    "vendor", ".idea", ".vscode", "coverage", ".pytest_cache", ".mypy_cache", ".ruff_cache", "site-packages",
    ".tox", "bower_components", ".gradle", ".cache",
})
SECRET_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "credentials.json",
    "secrets.yml", "secrets.yaml", "*.sqlite", "*.sqlite3", "*.db", ".npmrc", ".pypirc", ".netrc",
)
SECRET_ALLOW = frozenset({".env.example", ".env.sample", ".env.template"})

LANGUAGE_BY_EXT = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".ts": "typescript",
    ".tsx": "tsx", ".java": "java", ".go": "go", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp",
    ".c": "c", ".h": "c", ".cs": "csharp", ".php": "php", ".rb": "ruby", ".rs": "rust", ".kt": "kotlin",
}
DOC_EXT = {".md", ".rst", ".txt", ".adoc"}
CONFIG_EXT = {".yaml", ".yml", ".toml", ".ini", ".cfg", ".json"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
REPORT_NAME = re.compile(r"junit|pytest|surefire|test[-_]?report|test[-_]?results|coverage", re.I)
SPEC_NAME = re.compile(r"openapi|swagger", re.I)
LOG_DIR = re.compile(r"^(.*[-_])?logs?$")
BINARY_OK = {FileCategory.IMAGE, FileCategory.PDF}


def is_skipped_dir(name: str) -> bool:
    return name in SKIP_DIRS or name.endswith(".egg-info")


def is_secret_file(rel_path: str) -> bool:
    name = PurePosixPath(rel_path).name
    if name in SECRET_ALLOW:
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in SECRET_PATTERNS)


def looks_binary(head: bytes) -> bool:
    return b"\x00" in head[:8192]


def classify_file(rel_path: str, head: bytes = b"") -> tuple[FileCategory, Optional[str]]:
    """
    Classify by path + first bytes (pass >= 4 KB of `head` for spec/report sniffing).
    Returns (category, language). UNSUPPORTED files are counted but not ingested.
    """
    path = PurePosixPath(rel_path.lower())
    ext = path.suffix
    in_log_dir = any(LOG_DIR.match(part) for part in path.parts[:-1])
    sniff = head[:4096].decode("utf-8", errors="ignore").lower()

    if ext in LANGUAGE_BY_EXT:
        return FileCategory.SOURCE_CODE, LANGUAGE_BY_EXT[ext]
    if ext == ".pdf":
        return FileCategory.PDF, None
    if ext in IMAGE_EXT:
        return FileCategory.IMAGE, None
    if ext == ".sql":
        return FileCategory.SQL_SCHEMA, "sql"
    if ext == ".log":
        return FileCategory.LOG, None
    if ext in {".xml", ".html", ".json"} and (REPORT_NAME.search(path.name) or "<testsuite" in sniff):
        return FileCategory.TEST_REPORT, None
    if ext in {".json", ".yaml", ".yml"} and (SPEC_NAME.search(path.name) or '"openapi"' in sniff
                                              or "openapi:" in sniff or "swagger" in sniff):
        return FileCategory.API_SPEC, None
    if ext in {".txt", ".json"} and in_log_dir:
        return FileCategory.LOG, None
    if ext in DOC_EXT:
        return FileCategory.DOCUMENTATION, None
    if ext in CONFIG_EXT:
        return FileCategory.CONFIG, None
    if path.name in {"dockerfile", "makefile", "readme", "license", "copying"}:
        return FileCategory.DOCUMENTATION, None
    return FileCategory.UNSUPPORTED, None
