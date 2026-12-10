"""
SHARED CONTRACT (owner: Integration Lead) — deterministic text utilities.

`code_tokenize` is the ONE tokenizer for BM25 indexing (Agent 2) and BM25 querying
(Agent 3). Never re-implement it: import it.
"""

from __future__ import annotations

import re

_SPLIT_NON_ALNUM = re.compile(r"[^0-9A-Za-z]+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_STOPWORDS = frozenset({"the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "self", "this"})


def code_tokenize(text: str) -> list[str]:
    """
    Code-aware tokenization, lowercased.

    `verifyAccessToken`  -> ["verifyaccesstoken", "verify", "access", "token"]
    `get_user_by_email`  -> ["get_user_by_email", "get", "user", "by", "email"]
    `/api/auth/login`    -> ["api", "auth", "login"]
    The full identifier is kept so exact symbol names rank highest in BM25.
    """
    tokens: list[str] = []
    for raw in re.findall(r"[A-Za-z0-9_]+", text or ""):
        lowered = raw.lower()
        parts: list[str] = []
        for piece in _SPLIT_NON_ALNUM.split(raw.replace("_", " ")):
            if piece:
                parts.extend(p for p in _CAMEL_BOUNDARY.split(piece) if p)
        if len(parts) > 1:
            tokens.append(lowered)
        for part in parts:
            low = part.lower()
            if low and low not in _STOPWORDS:
                tokens.append(low)
    return tokens


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate used for evidence budgeting (≈4 chars/token)."""
    return max(1, len(text or "") // 4)
