"""Pluggable LLM providers: Gemini API free tier (primary) and optional local Ollama."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Protocol

import httpx
from google import genai
from google.genai import types
from google.genai.errors import APIError

from app.config import Settings
from app.generation.schemas import SYSTEM_PROMPT, LlmGeneratedAnswer


class ProviderError(Exception):
    """Base error for pluggable LLM generation failures."""

    def __init__(self, status_code: str, message: str) -> None:
        super().__init__(message)
        # "provider_unavailable" | "quota_exhausted" | "generation_failed"
        self.status_code = status_code


@dataclass(frozen=True)
class GenerationOutput:
    """Raw structured response and token metadata from an LLMProvider."""

    raw_text: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float = 0.0


class LLMProvider(Protocol):
    """Abstract pluggable LLM provider."""

    provider_name: str
    model_name: str

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float = 30.0,
    ) -> GenerationOutput:
        """Generate a structured JSON string matching LlmGeneratedAnswer."""


class GeminiFreeTierProvider:
    """Google Gemini API free-tier provider via official google-genai SDK."""

    provider_name = "gemini"

    def __init__(self, *, api_key: str, model_name: str = "gemini-2.5-flash-lite") -> None:
        if not api_key or not api_key.strip():
            raise ProviderError("provider_unavailable", "GEMINI_API_KEY is not configured")
        self.model_name = model_name
        self._client = genai.Client(api_key=api_key.strip())

    def generate_structured(
        self,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        user_prompt: str,
        timeout_seconds: float = 30.0,
    ) -> GenerationOutput:
        """Call Gemini free tier with strict JSON schema and no search/tool grounding."""
        t0 = time.perf_counter()
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.1,
            max_output_tokens=768,
            response_mime_type="application/json",
            response_schema=LlmGeneratedAnswer,
        )

        # At most 1 transient retry for temporary 429/503; never retry exhausted daily quota
        for attempt in range(2):
            try:
                resp = self._client.models.generate_content(
                    model=self.model_name,
                    contents=user_prompt,
                    config=config,
                )
                text = (resp.text or "").strip()
                if not text:
                    raise ProviderError("generation_failed", "Gemini returned empty output")
                usage = getattr(resp, "usage_metadata", None)
                in_tok = getattr(usage, "prompt_token_count", None) if usage else None
                out_tok = getattr(usage, "candidates_token_count", None) if usage else None
                return GenerationOutput(
                    raw_text=text,
                    provider=self.provider_name,
                    model=self.model_name,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                )
            except APIError as exc:
                msg_low = str(exc).lower()
                code = getattr(exc, "code", None)
                if code == 429 or "resource_exhausted" in msg_low or "quota" in msg_low:
                    if "daily" in msg_low or "per day" in msg_low or attempt >= 1:
                        raise ProviderError(
                            "quota_exhausted",
                            "Gemini free-tier quota or rate limit exceeded (no paid fallback)",
                        ) from exc
                    time.sleep(1.0)
                    continue
                if code in {401, 403, 404}:
                    raise ProviderError(
                        "provider_unavailable",
                        f"Gemini provider unavailable or unauthorized (HTTP {code})",
                    ) from exc
                if attempt == 0 and code in {500, 502, 503, 504}:
                    time.sleep(2.0)
                    continue
                raise ProviderError(
                    "generation_failed",
                    f"Gemini API error (HTTP {code or 'unknown'})",
                ) from exc
            except TimeoutError as exc:
                raise ProviderError("provider_unavailable", "Gemini request timed out") from exc
            except ProviderError:
                raise
            except Exception as exc:
                raise ProviderError(
                    "generation_failed",
                    f"Gemini call failed: {type(exc).__name__}",
                ) from exc

        raise ProviderError("generation_failed", "Gemini generation exhausted retries")


class OllamaOptionalProvider:
    """Optional local Ollama provider (deferred/disabled until explicitly installed)."""

    provider_name = "ollama"

    def __init__(self, *, base_url: str, model_name: str, context_tokens: int = 2048) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.context_tokens = context_tokens

    def generate_structured(
        self,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        user_prompt: str,
        timeout_seconds: float = 60.0,
    ) -> GenerationOutput:
        """Call local Ollama /api/chat without streaming."""
        t0 = time.perf_counter()
        try:
            resp = httpx.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": self.model_name,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0.1, "num_ctx": self.context_tokens},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=timeout_seconds,
            )
            resp.raise_for_status()
            data = resp.json()
            text = str((data.get("message") or {}).get("content") or "").strip()
            if not text:
                raise ProviderError("generation_failed", "Ollama returned empty output")
            return GenerationOutput(
                raw_text=text,
                provider=self.provider_name,
                model=self.model_name,
                input_tokens=data.get("prompt_eval_count"),
                output_tokens=data.get("eval_count"),
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )
        except httpx.HTTPError as exc:
            raise ProviderError(
                "provider_unavailable",
                f"Local Ollama unavailable: {type(exc).__name__}",
            ) from exc


def build_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate configured pluggable LLMProvider."""
    if settings.llm_provider == "gemini":
        key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
        return GeminiFreeTierProvider(api_key=key, model_name=settings.llm_model)
    return OllamaOptionalProvider(
        base_url=settings.ollama_base_url,
        model_name=settings.ollama_model,
        context_tokens=settings.llm_context_tokens,
    )
