"""
SHARED CONTRACT (owner: Integration Lead) — the ONLY gateway to Gemini (`google-genai` >= 3.8).

All AI calls (vision/OCR, embeddings, reasoning, verifier, reranker, eval judge) go through
`gemini_client` so model IDs, thinking levels, timeouts, retries and token accounting come from `.env`.

Verified offline against google-genai 3.8.0 (no API call made):
  * types.ThinkingConfig(thinking_level=...) accepts MINIMAL | LOW | MEDIUM | HIGH | XHIGH
  * GenerateContentConfig(response_mime_type="application/json", response_schema=<pydantic>) is supported
  * Developer-API mode rejects schemas containing `additionalProperties` (dict / Any fields) — see
    check_schema_compatible() and app/schemas/llm.py
  * HttpOptions(timeout=<milliseconds>)
NOT verified (needs a key): that the configured model IDs exist and support thinking_level / structured
output / image input / task_type. Run `python scripts/smoke_check.py --live` before relying on them.

Synchronous by design: call from worker threads (FastAPI `def` endpoints, ThreadPoolExecutor,
or `asyncio.to_thread`). Never call from inside an `async def` without a thread hop.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, Optional, Sequence, Type, TypeVar, Union

import numpy as np
from pydantic import BaseModel, ValidationError

from app.config import settings

logger = logging.getLogger(__name__)
TModel = TypeVar("TModel", bound=BaseModel)

# An image is a file path, or (raw bytes, mime type) e.g. a rendered PDF page.
ImageInput = Union[str, Path, tuple[bytes, str]]
SUPPORTED_IMAGE_MIME = {"image/png", "image/jpeg", "image/webp", "image/heic", "image/heif"}
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
EMBED_MAX_CHARS = 6000  # conservative per-text cap; long chunks are truncated before embedding


class GeminiUnavailableError(RuntimeError):
    """GEMINI_API_KEY missing/placeholder. Agent 1 maps this to HTTP 503 LLM_UNAVAILABLE."""


class GeminiCallError(RuntimeError):
    """A Gemini call failed after bounded retries."""


class StructuredOutputError(GeminiCallError):
    """The model response could not be parsed into the requested schema."""


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    calls: int = 0

    def add(self, other: "LLMUsage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.thinking_tokens += other.thinking_tokens
        self.calls += other.calls

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.thinking_tokens


@dataclass
class LLMResult:
    text: str
    usage: LLMUsage = field(default_factory=LLMUsage)


@dataclass
class StructuredResult(Generic[TModel]):
    parsed: TModel
    raw_text: str
    usage: LLMUsage = field(default_factory=LLMUsage)


class _DevApiProbe:
    """Minimal stand-in so the SDK's schema transformer applies Developer-API rules offline."""

    vertexai = False


class GeminiClient:
    """Thread-safe lazy wrapper around `google.genai.Client`."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        self._api_key = api_key
        self._client = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    def _get_client(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    key = (self._api_key or settings.gemini_api_key or "").strip()
                    if not key or key.startswith("REPLACE_WITH"):
                        raise GeminiUnavailableError(
                            "GEMINI_API_KEY is not configured. Set it in the project-root .env file."
                        )
                    from google import genai
                    from google.genai import types

                    self._client = genai.Client(
                        api_key=key,
                        http_options=types.HttpOptions(timeout=settings.gemini_request_timeout_seconds * 1000),
                    )
        return self._client

    @staticmethod
    def check_schema_compatible(schema: Type[BaseModel]) -> None:
        """Raise ValueError if `schema` cannot be sent as a Developer-API response_schema. No network."""
        from google.genai import _transformers

        _transformers.t_schema(_DevApiProbe(), schema)  # type: ignore[arg-type]

    # ----------------------------------------------------------- generation
    def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: Optional[str] = None,
        images: Optional[Sequence[ImageInput]] = None,
        model: Optional[str] = None,
        thinking_level: Optional[str] = None,
        temperature: Optional[float] = None,
    ) -> LLMResult:
        response, usage = self._generate(prompt, None, system_instruction, images, model, thinking_level, temperature)
        return LLMResult(text=getattr(response, "text", None) or "", usage=usage)

    def generate_structured(
        self,
        prompt: str,
        schema: Type[TModel],
        *,
        system_instruction: Optional[str] = None,
        images: Optional[Sequence[ImageInput]] = None,
        model: Optional[str] = None,
        thinking_level: Optional[str] = None,
        temperature: Optional[float] = None,
    ) -> StructuredResult[TModel]:
        """
        JSON-mode call validated into `schema` (must be in app.schemas.llm.GEMINI_RESPONSE_SCHEMAS).
        Retries once more on unparsable output, then raises StructuredOutputError — callers MUST
        catch it and degrade (e.g. abstain / mark PARTIAL), never crash the request.
        """
        total = LLMUsage()
        last_text = ""
        for attempt in range(2):
            response, usage = self._generate(
                prompt, schema, system_instruction, images, model, thinking_level, temperature
            )
            total.add(usage)
            last_text = getattr(response, "text", None) or ""
            parsed = getattr(response, "parsed", None)
            try:
                if isinstance(parsed, schema):
                    return StructuredResult(parsed=parsed, raw_text=last_text, usage=total)
                cleaned = last_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                return StructuredResult(parsed=schema.model_validate(json.loads(cleaned)), raw_text=last_text, usage=total)
            except (ValidationError, json.JSONDecodeError, ValueError) as exc:
                logger.warning("Structured output parse failed for %s (attempt %s): %s", schema.__name__, attempt + 1, exc)
        raise StructuredOutputError(f"Could not parse {schema.__name__} from model output: {last_text[:300]!r}")

    def _generate(
        self,
        prompt: str,
        schema: Optional[Type[BaseModel]],
        system_instruction: Optional[str],
        images: Optional[Sequence[ImageInput]],
        model: Optional[str],
        thinking_level: Optional[str],
        temperature: Optional[float],
    ):
        from google.genai import errors, types

        client = self._get_client()
        has_images = bool(images)
        target_model = model or (settings.gemini_vision_model if has_images else settings.gemini_reasoning_model)
        level = (
            thinking_level
            if thinking_level is not None
            else (settings.gemini_vision_thinking_level if has_images else settings.gemini_reasoning_thinking_level)
        )

        contents: list[Any] = [self._image_part(img) for img in (images or [])]
        contents.append(prompt)

        def _make_config(thinking: str):
            ck: dict[str, Any] = {}
            if thinking:
                ck["thinking_config"] = types.ThinkingConfig(thinking_level=thinking)
            if temperature is not None:  # default: model default (recommended for thinking models)
                ck["temperature"] = temperature
            if system_instruction:
                ck["system_instruction"] = system_instruction
            if schema is not None:
                ck["response_mime_type"] = "application/json"
                ck["response_schema"] = schema
            return types.GenerateContentConfig(**ck)

        config = _make_config(level)
        last_err: Optional[Exception] = None
        retryable_failure = False
        for attempt in range(settings.gemini_max_retries + 1):
            try:
                response = client.models.generate_content(model=target_model, contents=contents, config=config)
                return response, self._usage(response)
            except errors.APIError as exc:
                last_err = exc
                code = getattr(exc, "code", None)
                if code not in _RETRYABLE_STATUS:
                    retryable_failure = False
                    break  # 400/401/403/404: retrying cannot help
                retryable_failure = True
                # Daily quota exhaustion cannot be resolved by short sleeps; fail over immediately.
                if code == 429 and ("PerDay" in str(exc) or "requests per day" in str(exc).lower()):
                    logger.warning("Gemini daily quota exhausted for %s; skipping retries for failover.", target_model)
                    break
            except Exception as exc:  # network / timeout
                last_err = exc
                retryable_failure = True
            logger.warning("Gemini generate_content attempt %s failed (%s): %s", attempt + 1, target_model, last_err)
            if attempt < settings.gemini_max_retries:
                time.sleep(2.0 * (attempt + 1))

        # Optional Gemini-only failover if primary model hits transient 503/504/429 demand spikes
        fb_model = (settings.gemini_fallback_model or "").strip()
        if retryable_failure and fb_model and fb_model != target_model:
            logger.warning(
                "Primary Gemini model %s failed with retryable error; failing over to %s (%s)",
                target_model,
                fb_model,
                settings.gemini_fallback_thinking_level or "default",
            )
            fb_config = _make_config(settings.gemini_fallback_thinking_level)
            for fb_attempt in range(2):
                try:
                    response = client.models.generate_content(model=fb_model, contents=contents, config=fb_config)
                    return response, self._usage(response)
                except Exception as fb_exc:  # noqa: BLE001
                    logger.warning(
                        "Fallback Gemini model %s attempt %s failed: %s", fb_model, fb_attempt + 1, fb_exc
                    )
                    last_err = fb_exc
                    if fb_attempt == 0:
                        time.sleep(2.0)

        raise GeminiCallError(f"Gemini generate_content failed ({target_model}): {last_err}") from last_err

    @staticmethod
    def _image_part(image: ImageInput):
        from google.genai import types

        if isinstance(image, tuple):
            data, mime_type = image
        else:
            path = Path(image)
            if not path.is_file():
                raise FileNotFoundError(f"Image artifact not found: {path}")
            mime_type = mimetypes.guess_type(str(path))[0] or ""
            data = path.read_bytes()
        if mime_type not in SUPPORTED_IMAGE_MIME:
            # SVG must go through the deterministic SVG-text path (or be rasterized) — never sent raw.
            raise ValueError(f"Unsupported image mime type for Gemini vision: {mime_type!r}")
        return types.Part.from_bytes(data=data, mime_type=mime_type)

    @staticmethod
    def _usage(response: Any) -> LLMUsage:
        meta = getattr(response, "usage_metadata", None)
        return LLMUsage(
            input_tokens=int(getattr(meta, "prompt_token_count", 0) or 0),
            output_tokens=int(getattr(meta, "candidates_token_count", 0) or 0),
            thinking_tokens=int(getattr(meta, "thoughts_token_count", 0) or 0),
            calls=1,
        )

    # ------------------------------------------------------------ embeddings
    def embed_texts(
        self,
        texts: list[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        batch_size: Optional[int] = None,
    ) -> np.ndarray:
        """
        Embed texts -> L2-normalized float32 array of shape (len(texts), settings.gemini_embedding_dim).
        Documents: task_type="RETRIEVAL_DOCUMENT" (Agent 2). Queries: task_type="RETRIEVAL_QUERY" (Agent 3).
        Raises GeminiCallError on failure — Agent 2 catches it and degrades to BM25-only (PARTIAL_READY).
        """
        from google.genai import errors, types

        dim = settings.gemini_embedding_dim
        if not texts:
            return np.zeros((0, dim), dtype=np.float32)

        client = self._get_client()
        step = batch_size or settings.gemini_embedding_batch_size
        cfg: dict[str, Any] = {"output_dimensionality": dim}
        if settings.gemini_embedding_use_task_type:
            cfg["task_type"] = task_type
        config = types.EmbedContentConfig(**cfg)

        vectors: list[list[float]] = []
        for start in range(0, len(texts), step):
            batch = [(t[:EMBED_MAX_CHARS] if t and t.strip() else " ") for t in texts[start : start + step]]
            # Wrap each text as its own Content object so multimodal embedding models
            # (e.g. gemini-embedding-2) produce one vector per item rather than collapsing
            # a plain list[str] into a single multi-part Content (1xdim).
            batch_contents = [
                types.Content(parts=[types.Part.from_text(text=t)]) for t in batch
            ]
            last_err: Optional[Exception] = None
            for attempt in range(settings.gemini_max_retries + 1):
                try:
                    response = client.models.embed_content(
                        model=settings.gemini_embedding_model, contents=batch_contents, config=config
                    )
                    got = [list(e.values) for e in response.embeddings]
                    if len(got) != len(batch) or any(len(v) != dim for v in got):
                        raise GeminiCallError(
                            f"Embedding shape mismatch: expected {len(batch)}x{dim}, got {len(got)}x{len(got[0]) if got else 0}"
                        )
                    vectors.extend(got)
                    last_err = None
                    break
                except errors.APIError as exc:
                    last_err = exc
                    code = getattr(exc, "code", None)
                    if code not in _RETRYABLE_STATUS:
                        break
                    if code == 429 and ("PerDay" in str(exc) or "requests per day" in str(exc).lower()):
                        logger.warning("Gemini embedding daily quota exhausted; aborting retries.")
                        break
                except Exception as exc:
                    last_err = exc
                logger.warning("Gemini embed batch @%s attempt %s failed: %s", start, attempt + 1, last_err)
                if attempt < settings.gemini_max_retries:
                    delay = 2.0 * (attempt + 1)
                    # Honor server-requested retryDelay (e.g. 'retryDelay': '58s') on RPM 429s
                    m = re.search(r"retry(?:Delay['\"]?\s*[:=]\s*['\"]?| in\s+)(\d+(?:\.\d+)?)s", str(last_err))
                    if m and "429" in str(last_err):
                        delay = min(65.0, max(delay, float(m.group(1)) + 1.5))
                        logger.info("Embedding rate-limited (429 RPM); waiting %.1fs before retry...", delay)
                    time.sleep(delay)
            if last_err is not None:
                raise GeminiCallError(f"Gemini embed_content failed: {last_err}") from last_err

        matrix = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return (matrix / np.where(norms == 0, 1.0, norms)).astype(np.float32)


gemini_client = GeminiClient()
