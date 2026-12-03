"""Application configuration and security boundary validation."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment / .env."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_mode: Literal["fixture", "live"] = "fixture"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1024, le=65535)
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    demo_session_secret: SecretStr = SecretStr("sarathi-local-demo-session-signing-key")

    database_url: str
    migration_database_url: str | None = None

    hardware_profile: Literal["A", "B", "C", "C_ULTRA_LITE"] = "C_ULTRA_LITE"
    dense_model: str = "BAAI/bge-small-en-v1.5"
    dense_dimension: int = Field(default=384, gt=0)
    embedding_table: str = "chunk_embeddings_bge_small_en_v15_384"
    vector_search_mode: Literal["exact", "hnsw"] = "exact"
    fts_config_prose: str = "english"
    fts_config_identifiers: str = "simple"

    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    reranker_enabled: bool = True
    reranker_max_length: int = Field(default=512, ge=128)
    rerank_query_token_budget: int = Field(default=64, ge=16)
    chunk_target_tokens: int = Field(default=280, ge=64)
    chunk_max_tokens: int = Field(default=440, ge=64)

    dense_top_k: int = Field(default=20, ge=1)
    lexical_top_k: int = Field(default=20, ge=1)
    rerank_top_n: int = Field(default=10, ge=1)
    evidence_top_k: int = Field(default=5, ge=1)
    teams_gap_minutes: int = Field(default=30, ge=1)

    llm_provider: Literal["gemini", "ollama"] = "gemini"
    llm_model: str = "gemini-2.5-flash-lite"
    gemini_api_key: SecretStr | None = None
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:1.7b"
    llm_context_tokens: int = Field(default=2048, ge=512)

    allow_live_connectors: bool = False
    github_base_url: str = "https://api.github.com"
    jira_base_url: str = ""

    @field_validator("app_host")
    @classmethod
    def validate_loopback_host(cls, value: str) -> str:
        """Restrict backend binding to loopback addresses only."""
        if value not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("APP_HOST must be a loopback address (127.0.0.1/localhost)")
        return value

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def reject_admin_credentials(cls, value: str | None) -> str | None:
        """Ensure postgres_admin credentials are never configured in backend env."""
        if value is None:
            return None
        parsed = urlparse(value)
        if parsed.username == "postgres_admin":
            raise ValueError("postgres_admin credentials must never be used in backend config")
        if not parsed.scheme.startswith("postgresql"):
            raise ValueError("Database URL must use PostgreSQL")
        return value

    @model_validator(mode="after")
    def validate_security_boundaries(self) -> Settings:
        """Enforce synthetic-only guard for Gemini free tier and runtime role separation."""
        runtime_user = urlparse(self.database_url).username
        if runtime_user == "sarathi_owner":
            raise ValueError("DATABASE_URL must use restricted runtime role, not sarathi_owner")
        if self.llm_provider == "gemini" and (
            self.app_mode != "fixture" or self.allow_live_connectors
        ):
            raise ValueError(
                "Gemini free tier is restricted to synthetic fixture mode only "
                "(APP_MODE=fixture and ALLOW_LIVE_CONNECTORS=false)"
            )
        return self

    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
