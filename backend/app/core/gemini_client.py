"""
FROZEN SHARED CONTRACT — Gemini-Only AI Client Wrapper (`google-genai`).

All AI operations across Agent 2 (OCR/Vision, Embeddings, Cross-Modal LLM) and
Agent 3 (Reasoning Calls 1-4, Vision Inspection, Optional Reranker, Eval Judge)
MUST route through this client so model names, thinking levels, retries, and
token accounting stay 100% consistent with `.env`.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Type, TypeVar

import numpy as np
from pydantic import BaseModel

from app.config import ThinkingLevel, settings

logger = logging.getLogger(__name__)
TModel = TypeVar("TModel", bound=BaseModel)


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0


@dataclass
class LLMResult:
    text: str
    usage: LLMUsage
    parsed: Optional[Any] = None


class GeminiClient:
    """Thread-safe lazy wrapper around the official `google-genai` SDK."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        self._api_key = api_key or settings.gemini_api_key
        self._client = None

    def _get_client(self):
        if self._client is None:
            if not self._api_key or self._api_key.startswith("REPLACE_WITH"):
                raise RuntimeError(
                    "GEMINI_API_KEY is not configured. Copy .env.example to .env and set a valid GEMINI_API_KEY."
                )
            from google import genai

            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def generate_text(
        self,
        prompt: str,
        *,
        system_instruction: Optional[str] = None,
        model: Optional[str] = None,
        thinking_level: Optional[ThinkingLevel] = None,
        temperature: float = 0.2,
        response_schema: Optional[Type[TModel]] = None,
        max_retries: int = 2,
    ) -> LLMResult:
        """Call Gemini reasoning model (`gemini-4-hydrogen` with configurable thinking level)."""
        from google.genai import types

        client = self._get_client()
        target_model = model or settings.gemini_reasoning_model
        target_thinking = thinking_level or settings.gemini_reasoning_thinking_level

        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "thinking_config": types.ThinkingConfig(thinking_level=target_thinking),
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction
        if response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = response_schema

        config = types.GenerateContentConfig(**config_kwargs)

        last_err: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=target_model,
                    contents=prompt,
                    config=config,
                )
                return self._extract_result(response, response_schema)
            except Exception as exc:
                last_err = exc
                logger.warning("Gemini generate_text attempt %s failed: %s", attempt + 1, exc)
                if attempt < max_retries:
                    time.sleep(1.5 * (attempt + 1))

        raise RuntimeError(f"Gemini generate_text failed after {max_retries + 1} attempts: {last_err}") from last_err

    def generate_with_image(
        self,
        prompt: str,
        image_path: str | Path,
        *,
        system_instruction: Optional[str] = None,
        model: Optional[str] = None,
        thinking_level: Optional[ThinkingLevel] = None,
        temperature: float = 0.1,
        response_schema: Optional[Type[TModel]] = None,
        max_retries: int = 2,
    ) -> LLMResult:
        """Multimodal Vision & OCR call using Gemini (`gemini-4-hydrogen`)."""
        from google.genai import types

        client = self._get_client()
        path = Path(image_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Image artifact not found: {path}")

        mime_type, _ = mimetypes.guess_type(str(path))
        if not mime_type or not mime_type.startswith("image/"):
            mime_type = "image/png"

        image_bytes = path.read_bytes()
        image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)

        target_model = model or settings.gemini_vision_model
        target_thinking = thinking_level or settings.gemini_vision_thinking_level

        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "thinking_config": types.ThinkingConfig(thinking_level=target_thinking),
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction
        if response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = response_schema

        config = types.GenerateContentConfig(**config_kwargs)

        last_err: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=target_model,
                    contents=[image_part, prompt],
                    config=config,
                )
                return self._extract_result(response, response_schema)
            except Exception as exc:
                last_err = exc
                logger.warning("Gemini generate_with_image attempt %s failed: %s", attempt + 1, exc)
                if attempt < max_retries:
                    time.sleep(1.5 * (attempt + 1))

        raise RuntimeError(
            f"Gemini generate_with_image failed after {max_retries + 1} attempts: {last_err}"
        ) from last_err

    def embed_texts(
        self,
        texts: list[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        output_dimensionality: Optional[int] = None,
        batch_size: Optional[int] = None,
        max_retries: int = 2,
    ) -> np.ndarray:
        """
        Batch-embed texts with `gemini-embedding-2` and return an L2-normalized
        float32 NumPy array of shape `(len(texts), dim)` ready for FAISS `IndexFlatIP`.
        """
        from google.genai import types

        dim = output_dimensionality or settings.gemini_embedding_dim
        if not texts:
            return np.zeros((0, dim), dtype=np.float32)

        client = self._get_client()
        step = batch_size or settings.gemini_embedding_batch_size
        config = types.EmbedContentConfig(
            task_type=task_type,
            output_dimensionality=dim,
        )

        all_vectors: list[list[float]] = []
        for start in range(0, len(texts), step):
            batch = [t if t.strip() else " " for t in texts[start : start + step]]
            last_err: Optional[Exception] = None
            for attempt in range(max_retries + 1):
                try:
                    response = client.models.embed_content(
                        model=settings.gemini_embedding_model,
                        contents=batch,
                        config=config,
                    )
                    for emb in response.embeddings:
                        all_vectors.append(list(emb.values))
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    logger.warning("Gemini embed_texts batch %s attempt %s failed: %s", start, attempt + 1, exc)
                    if attempt < max_retries:
                        time.sleep(1.5 * (attempt + 1))
            if last_err is not None:
                raise RuntimeError(f"Gemini embed_texts failed: {last_err}") from last_err

        matrix = np.asarray(all_vectors, dtype=np.float32)
        # L2-normalize so inner product equals cosine similarity (especially important for MRL < 3072 dims)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1.0, norms)
        return (matrix / norms).astype(np.float32)

    @staticmethod
    def _extract_result(response: Any, response_schema: Optional[Type[TModel]]) -> LLMResult:
        text = getattr(response, "text", None) or ""
        usage_meta = getattr(response, "usage_metadata", None)
        usage = LLMUsage(
            input_tokens=int(getattr(usage_meta, "prompt_token_count", 0) or 0),
            output_tokens=int(getattr(usage_meta, "candidates_token_count", 0) or 0),
            thinking_tokens=int(getattr(usage_meta, "thoughts_token_count", 0) or 0),
        )
        parsed = None
        if response_schema is not None:
            parsed_attr = getattr(response, "parsed", None)
            if isinstance(parsed_attr, response_schema):
                parsed = parsed_attr
            elif text.strip():
                try:
                    parsed = response_schema.model_validate_json(text)
                except Exception:
                    cleaned = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
                    parsed = response_schema.model_validate(json.loads(cleaned))
        return LLMResult(text=text, usage=usage, parsed=parsed)


gemini_client = GeminiClient()
