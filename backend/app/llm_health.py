"""Pluggable LLM provider readiness probe (without premature model downloads)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.config import Settings


@dataclass(frozen=True)
class LLMHealth:
    """Honest readiness status for the configured LLM provider."""

    provider: str
    model: str
    status: str  # "configured" | "not_configured" | "reachable" | "unavailable"
    synthetic_only_guard: bool
    detail: str


def check_llm_health(settings: Settings) -> LLMHealth:
    """Report readiness for Gemini (free tier, synthetic-only) or Ollama (optional local)."""
    if settings.llm_provider == "gemini":
        key = settings.gemini_api_key.get_secret_value().strip() if settings.gemini_api_key else ""
        if not key:
            return LLMHealth(
                provider="gemini",
                model=settings.llm_model,
                status="not_configured",
                synthetic_only_guard=True,
                detail=(
                    "GEMINI_API_KEY not yet set in backend .env "
                    "(live test deferred to Module 08)"
                ),
            )
        return LLMHealth(
            provider="gemini",
            model=settings.llm_model,
            status="configured",
            synthetic_only_guard=True,
            detail="Gemini free-tier key configured in backend env; synthetic-only guard active",
        )

    # Optional local Ollama provider
    try:
        resp = httpx.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags", timeout=2.0)
        if resp.status_code == 200:
            return LLMHealth(
                provider="ollama",
                model=settings.ollama_model,
                status="reachable",
                synthetic_only_guard=False,
                detail="Local Ollama API reachable",
            )
        return LLMHealth(
            provider="ollama",
            model=settings.ollama_model,
            status="unavailable",
            synthetic_only_guard=False,
            detail=f"Ollama returned HTTP {resp.status_code}",
        )
    except Exception:
        return LLMHealth(
            provider="ollama",
            model=settings.ollama_model,
            status="unavailable",
            synthetic_only_guard=False,
            detail="Ollama not installed or not running (deferred until local private mode)",
        )
