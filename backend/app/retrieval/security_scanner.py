"""
Deterministic static security scanner over repository source & evidence (Agent 3, Phase 1).

Uses Python `ast` where applicable plus targeted regex rules for cross-language coverage.
Read-only, never executes repository code, accesses files exclusively via `safe_resolve`.
Every finding is returned as an `EvidenceObject` with `modality=Modality.FINDING` and a
stable ID from `make_evidence_id(..., kind="tool:static_security_scan")`.
"""

from __future__ import annotations

import ast
import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.core.file_types import looks_binary
from app.core.storage import UnsafePathError, make_evidence_id, normalize_rel_path, safe_resolve
from app.retrieval.repo_loader import RepoIndexBundle
from app.schemas.evidence import EvidenceObject, Modality

logger = logging.getLogger(__name__)

_SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
_SCANNABLE_MODALITIES = {
    Modality.CODE,
    Modality.CONFIG,
    Modality.API_SPEC,
    Modality.SQL_SCHEMA,
}
_SCANNABLE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".html", ".htm", ".jinja", ".jinja2",
    ".j2", ".djhtml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".json", ".java",
    ".go", ".rb", ".php", ".cs", ".sql",
}

_PLACEHOLDER_MARKERS = (
    "replace_with",
    "changeme",
    "change_me",
    "your_",
    "example",
    "dummy",
    "placeholder",
    "fake",
    "sample",
    "test_secret",
    "xxxx",
    "000000",
    "todo",
)

# Regex patterns for secrets and cross-language rules
_HIGH_CONFIDENCE_SECRET_PATTERNS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "hardcoded_google_api_key",
        "high",
        "Hard-coded Google API key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ),
    (
        "hardcoded_openai_or_stripe_key",
        "high",
        "Hard-coded secret API token (sk-...)",
        re.compile(r"\bsk-(?:live|test|proj)?[0-9A-Za-z_-]{20,}\b"),
    ),
    (
        "hardcoded_github_token",
        "high",
        "Hard-coded GitHub personal access token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{30,}\b"),
    ),
    (
        "hardcoded_aws_key",
        "high",
        "Hard-coded AWS Access Key ID",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    ),
    (
        "hardcoded_private_key",
        "critical",
        "Embedded private key block",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
)

_SECRET_ASSIGN_RE = re.compile(
    r"""(?i)\b([A-Z0-9_]*(?:SECRET_KEY|API_KEY|AUTH_TOKEN|ACCESS_TOKEN|PRIVATE_KEY|PASSWORD|PASSWD|DB_PASS|JWT_SECRET)[A-Z0-9_]*)\s*[:=]\s*["']([^"'\n]{8,})["']"""
)
_VERIFY_FALSE_RE = re.compile(r"""\bverify\s*=\s*False\b""")
_DEBUG_TRUE_RE = re.compile(r"""^\s*DEBUG\s*=\s*True\b""")
_ALLOWED_HOSTS_STAR_RE = re.compile(r"""^\s*ALLOWED_HOSTS\s*=\s*\[\s*['"]\*['"]\s*\]""")
_CSRF_EXEMPT_RE = re.compile(r"""@csrf_exempt\b|\bcsrf_exempt\s*\(""")
_MARK_SAFE_RE = re.compile(r"""\bmark_safe\s*\(|\|\s*safe\b""")
_XSS_DOM_RE = re.compile(r"""\bdangerouslySetInnerHTML\b|\.\s*innerHTML\s*=""")
_WEAK_HASH_RE = re.compile(r"""(?i)\b(?:hashlib\.)?(?:md5|sha1)\s*\(""")
_PASSWORD_CONTEXT_RE = re.compile(r"""(?i)\b(?:password|passwd|pwd|passphrase|credential|user_pass)\b""")
_NON_PY_EVAL_RE = re.compile(r"""\b(?:eval|exec)\s*\(""")
_NON_PY_SQL_RE = re.compile(
    r"""\.(?:execute|executemany|raw)\s*\(\s*(?:f["']|["'][^"']*(?:SELECT|INSERT|UPDATE|DELETE)[^"']*["']\s*(?:\+|%|\.format\())""",
    re.IGNORECASE,
)
_OPEN_REQUEST_RE = re.compile(r"""\bopen\s*\([^)\n]*\brequest\.[A-Za-z0-9_.\[\]'"]+""")


@dataclass
class _RawFinding:
    rule_id: str
    severity: str
    title: str
    description: str
    file_path: str
    match_line: int
    start_line: int
    end_line: int
    snippet: str


def _looks_placeholder(val: str) -> bool:
    low = val.strip().lower()
    if not low or len(low) < 8:
        return True
    if low.startswith("${") or low.startswith("$") or low.startswith("<") and low.endswith(">"):
        return True
    return any(marker in low for marker in _PLACEHOLDER_MARKERS)


def _line_context(lines: list[str], match_line: int, radius: int = 2) -> tuple[int, int, str]:
    total = len(lines)
    start = max(1, match_line - radius)
    end = min(total, match_line + radius)
    excerpt = "\n".join(f"{ln}: {lines[ln - 1]}" for ln in range(start, end + 1))
    return start, end, excerpt


def _is_dynamic_sql_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return True
    return False


def _expr_references_request(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == "request":
            return True
        if isinstance(sub, ast.Name) and sub.id == "request":
            return True
    return False


def _scan_python_ast(file_path: str, source: str, lines: list[str]) -> list[_RawFinding]:
    findings: list[_RawFinding] = []
    try:
        tree = ast.parse(source, filename=file_path)
    except SyntaxError:
        return findings

    def add(rule_id: str, severity: str, title: str, desc: str, lineno: int) -> None:
        start, end, snip = _line_context(lines, lineno)
        findings.append(
            _RawFinding(
                rule_id=rule_id,
                severity=severity,
                title=title,
                description=desc,
                file_path=file_path,
                match_line=lineno,
                start_line=start,
                end_line=end,
                snippet=snip,
            )
        )

    # Track variable assignments that build dynamic strings (for SQL injection detection)
    dynamic_vars: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_dynamic_sql_expr(node.value):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    dynamic_vars.add(tgt.id)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            lineno = getattr(node, "lineno", 1)
            func = node.func

            # eval(...) / exec(...)
            if isinstance(func, ast.Name) and func.id in {"eval", "exec"}:
                add(
                    "dangerous_eval_exec",
                    "high",
                    f"Use of {func.id}()",
                    f"Dynamic code execution via `{func.id}()` can enable arbitrary code execution if input is untrusted.",
                    lineno,
                )

            # open(request...)
            if isinstance(func, ast.Name) and func.id == "open" and node.args:
                if _expr_references_request(node.args[0]):
                    add(
                        "unvalidated_file_open",
                        "high",
                        "Potential path traversal in open(request...)",
                        "File path passed to `open()` directly references `request` data without visible sandbox validation.",
                        lineno,
                    )

            if isinstance(func, ast.Attribute):
                attr = func.attr
                owner = func.value.id if isinstance(func.value, ast.Name) else ""

                # Dynamic SQL passed to execute/executemany/raw
                if attr in {"execute", "executemany", "raw"} and node.args:
                    arg0 = node.args[0]
                    if _is_dynamic_sql_expr(arg0) or (isinstance(arg0, ast.Name) and arg0.id in dynamic_vars):
                        add(
                            "sql_injection",
                            "critical",
                            f"Dynamic SQL query passed to .{attr}()",
                            f"SQL string constructed via formatting/concatenation is passed to `.{attr}()` instead of parameterized queries.",
                            lineno,
                        )

                # subprocess(..., shell=True)
                if owner == "subprocess" or attr in {"Popen", "run", "call", "check_call", "check_output"}:
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            add(
                                "subprocess_shell_true",
                                "high",
                                "subprocess called with shell=True",
                                "Invoking a shell command with `shell=True` exposes the application to command injection.",
                                lineno,
                            )

                # os.system / os.popen
                if owner == "os" and attr in {"system", "popen"}:
                    add(
                        "os_system_command",
                        "high",
                        f"Use of os.{attr}()",
                        f"`os.{attr}()` invokes the system shell and is vulnerable to command injection.",
                        lineno,
                    )

                # pickle.load / pickle.loads
                if owner in {"pickle", "cPickle", "_pickle", "marshal"} and attr in {"load", "loads"}:
                    add(
                        "unsafe_deserialization_pickle",
                        "high",
                        f"Unsafe deserialization via {owner}.{attr}()",
                        f"Deserializing untrusted bytes with `{owner}.{attr}()` allows arbitrary code execution.",
                        lineno,
                    )

                # yaml.load without SafeLoader
                if owner == "yaml" and attr == "load":
                    safe_loaders = {"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"}
                    has_safe_loader = False
                    for kw in node.keywords:
                        if kw.arg == "Loader":
                            loader_name = (
                                kw.value.attr
                                if isinstance(kw.value, ast.Attribute)
                                else (kw.value.id if isinstance(kw.value, ast.Name) else "")
                            )
                            if loader_name in safe_loaders:
                                has_safe_loader = True
                    if not has_safe_loader:
                        add(
                            "unsafe_yaml_load",
                            "high",
                            "yaml.load() without SafeLoader",
                            "`yaml.load()` without `Loader=yaml.SafeLoader` (or `yaml.safe_load`) allows arbitrary object instantiation.",
                            lineno,
                        )

                # verify=False in HTTP calls
                for kw in node.keywords:
                    if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                        add(
                            "tls_verify_disabled",
                            "medium",
                            "TLS certificate verification disabled (verify=False)",
                            "Disabling TLS verification (`verify=False`) exposes outbound requests to man-in-the-middle attacks.",
                            lineno,
                        )

    return findings


def _scan_regex_rules(file_path: str, lines: list[str], is_python: bool) -> list[_RawFinding]:
    findings: list[_RawFinding] = []
    suffix = Path(file_path).suffix.lower()

    def add(rule_id: str, severity: str, title: str, desc: str, lineno: int) -> None:
        start, end, snip = _line_context(lines, lineno)
        findings.append(
            _RawFinding(
                rule_id=rule_id,
                severity=severity,
                title=title,
                description=desc,
                file_path=file_path,
                match_line=lineno,
                start_line=start,
                end_line=end,
                snippet=snip,
            )
        )

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue

        # High-confidence secret patterns
        for rule_id, sev, title, pattern in _HIGH_CONFIDENCE_SECRET_PATTERNS:
            if pattern.search(line):
                add(rule_id, sev, title, f"Detected pattern matching {title.lower()} in source file.", idx)

        # Hard-coded secret variable assignments
        m = _SECRET_ASSIGN_RE.search(line)
        if m:
            var_name, literal_val = m.group(1), m.group(2)
            if not _looks_placeholder(literal_val):
                add(
                    "hardcoded_secret",
                    "high",
                    f"Possible hard-coded secret assigned to {var_name}",
                    f"Sensitive variable `{var_name}` is assigned a non-placeholder string literal.",
                    idx,
                )

        if _DEBUG_TRUE_RE.search(line):
            add(
                "debug_mode_enabled",
                "medium",
                "DEBUG = True enabled",
                "Debug mode exposes tracebacks and sensitive configuration if left enabled in production.",
                idx,
            )

        if _ALLOWED_HOSTS_STAR_RE.search(line):
            add(
                "allowed_hosts_wildcard",
                "medium",
                "Wildcard ALLOWED_HOSTS = ['*']",
                "Allowing all hosts disables HTTP Host header validation.",
                idx,
            )

        if _CSRF_EXEMPT_RE.search(line):
            add(
                "csrf_exempt",
                "medium",
                "CSRF protection disabled (@csrf_exempt)",
                "Endpoint/view is marked `csrf_exempt`, bypassing cross-site request forgery checks.",
                idx,
            )

        if _MARK_SAFE_RE.search(line):
            add(
                "unsafe_html_mark_safe",
                "medium",
                "Unescaped HTML output (mark_safe / |safe)",
                "Marking strings as safe bypasses template auto-escaping and may allow XSS if input is user-controlled.",
                idx,
            )

        if _XSS_DOM_RE.search(line):
            add(
                "dom_xss_sink",
                "high",
                "DOM XSS sink (dangerouslySetInnerHTML / innerHTML)",
                "Direct HTML injection into the DOM can lead to cross-site scripting (XSS).",
                idx,
            )

        if _WEAK_HASH_RE.search(line):
            window = "\n".join(lines[max(0, idx - 4) : min(len(lines), idx + 3)])
            if _PASSWORD_CONTEXT_RE.search(window):
                add(
                    "weak_password_hash",
                    "high",
                    "Weak hash (MD5/SHA1) used in password context",
                    "MD5/SHA1 are unsuitable for password hashing; use bcrypt, scrypt, or Argon2.",
                    idx,
                )

        if _OPEN_REQUEST_RE.search(line) and not is_python:
            add(
                "unvalidated_file_open",
                "high",
                "Unvalidated open(request...)",
                "Opening a file directly from a request parameter may allow path traversal.",
                idx,
            )

        if not is_python:
            if _VERIFY_FALSE_RE.search(line):
                add(
                    "tls_verify_disabled",
                    "medium",
                    "TLS verification disabled (verify=False)",
                    "Disabling TLS certificate verification enables man-in-the-middle attacks.",
                    idx,
                )
            if suffix in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".php", ".rb"} and _NON_PY_EVAL_RE.search(line):
                if ".exec(" not in line:  # avoid RegExp.prototype.exec
                    add(
                        "dangerous_eval_exec",
                        "high",
                        "Dynamic code execution (eval/exec)",
                        "Use of `eval`/`exec` can lead to arbitrary code execution.",
                        idx,
                    )
            if _NON_PY_SQL_RE.search(line):
                add(
                    "sql_injection",
                    "critical",
                    "Potential dynamic SQL query construction",
                    "Dynamic string construction passed to SQL execution call.",
                    idx,
                )

    return findings


def _load_file_text(bundle: RepoIndexBundle, rel_path: str) -> Optional[str]:
    try:
        resolved = safe_resolve(bundle.repo_id, rel_path, "source")
        if resolved.is_file():
            raw = resolved.read_bytes()
            if looks_binary(raw):
                return None
            return raw.decode("utf-8", errors="replace")
    except (UnsafePathError, OSError):
        pass

    # Fallback: reconstruct from indexed evidence chunks if source file is not present on disk (e.g., dev fixture).
    eids = bundle.file_to_evidence.get(rel_path) or bundle.file_to_evidence_lower.get(rel_path.lower(), [])
    if not eids:
        return None
    parts = [bundle.evidence[eid].content for eid in eids if eid in bundle.evidence]
    return "\n".join(parts) if parts else None


def _collect_candidate_files(bundle: RepoIndexBundle, file_prefix: Optional[str]) -> list[str]:
    norm_prefix: Optional[str] = None
    if file_prefix and file_prefix.strip():
        cleaned = file_prefix.strip().replace("\\", "/").lstrip("./")
        if cleaned:
            norm_prefix = normalize_rel_path(cleaned)

    files: list[str] = []
    seen: set[str] = set()

    for rel_path, eids in bundle.file_to_evidence.items():
        if not eids:
            continue
        ev0 = bundle.evidence[eids[0]]
        suffix = Path(rel_path).suffix.lower()
        if ev0.modality not in _SCANNABLE_MODALITIES and suffix not in _SCANNABLE_EXTS:
            continue
        if norm_prefix is not None:
            if rel_path != norm_prefix and not rel_path.startswith(norm_prefix.rstrip("/") + "/"):
                continue
        if rel_path not in seen:
            seen.add(rel_path)
            files.append(rel_path)

    # Also allow scanning a specific file on disk even if not yet indexed in evidence.json
    if norm_prefix and norm_prefix not in seen:
        try:
            resolved = safe_resolve(bundle.repo_id, norm_prefix, "source")
            if resolved.is_file():
                files.append(norm_prefix)
        except UnsafePathError:
            pass

    # Prioritize non-test files first so real production findings rank ahead of test fixtures
    def _sort_key(fp: str) -> tuple[int, str]:
        low = fp.lower()
        is_test = 1 if ("/test" in low or low.startswith("test") or "_test." in low or ".spec." in low) else 0
        return (is_test, fp)

    files.sort(key=_sort_key)
    return files


def scan_repository(
    bundle: RepoIndexBundle,
    file_prefix: Optional[str] = None,
    max_findings: int = 30,
) -> list[EvidenceObject]:
    """
    Run deterministic static security rules over repository files (optionally restricted to `file_prefix`).
    Returns deduplicated `EvidenceObject(modality=Modality.FINDING)` items sorted by severity.
    """
    candidate_files = _collect_candidate_files(bundle, file_prefix)
    raw_findings: list[_RawFinding] = []
    seen_keys: set[tuple[str, str, int]] = set()

    for rel_path in candidate_files:
        text = _load_file_text(bundle, rel_path)
        if not text:
            continue
        lines = text.splitlines()
        if not lines:
            continue
        is_py = Path(rel_path).suffix.lower() == ".py"

        file_findings: list[_RawFinding] = []
        if is_py:
            file_findings.extend(_scan_python_ast(rel_path, text, lines))
        file_findings.extend(_scan_regex_rules(rel_path, lines, is_python=is_py))

        for item in file_findings:
            key = (item.rule_id, item.file_path, item.match_line)
            if key not in seen_keys:
                seen_keys.add(key)
                raw_findings.append(item)

    raw_findings.sort(
        key=lambda f: (-_SEVERITY_RANK.get(f.severity, 0), f.file_path, f.match_line, f.rule_id)
    )

    evidence_out: list[EvidenceObject] = []
    for f in raw_findings[:max_findings]:
        # Deterministic integer part derived from rule_id + match_line so multiple rules on the same line stay unique
        part_num = int(hashlib.sha1(f"{f.rule_id}:{f.match_line}".encode("utf-8")).hexdigest()[:6], 16)
        ev_id = make_evidence_id(
            f.file_path,
            start_line=f.start_line,
            end_line=f.end_line,
            part=part_num,
            kind="tool:static_security_scan",
        )
        content = (
            f"[STATIC SECURITY FINDING | {f.severity.upper()} | {f.rule_id}] {f.title}\n"
            f"Location: {f.file_path}:{f.match_line}\n"
            f"Details: {f.description}\n"
            f"Matched lines ({f.start_line}-{f.end_line}):\n{f.snippet}"
        )
        evidence_out.append(
            EvidenceObject(
                evidence_id=ev_id,
                repo_id=bundle.repo_id,
                modality=Modality.FINDING,
                file_path=f.file_path,
                content=content,
                summary=f"[{f.severity.upper()}] {f.title} ({f.file_path}:{f.match_line})",
                start_line=f.start_line,
                end_line=f.end_line,
                metadata={
                    "tool": "static_security_scan",
                    "rule_id": f.rule_id,
                    "severity": f.severity,
                    "title": f.title,
                    "match_line": f.match_line,
                },
            )
        )

    return evidence_out
