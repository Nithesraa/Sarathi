"""Module 01 tests: config validation, security boundaries, CORS, and real DB health."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.config import Settings, get_settings
from app.main import create_app


@pytest.mark.unit
def test_rejects_postgres_admin_in_database_url() -> None:
    """Backend config must never accept postgres_admin credentials."""
    with pytest.raises(ValidationError, match="postgres_admin"):
        Settings(
            database_url="postgresql+psycopg://postgres_admin:pw@127.0.0.1:5432/sarathi",
        )


@pytest.mark.unit
def test_rejects_owner_role_in_runtime_database_url() -> None:
    """Runtime DATABASE_URL must not use sarathi_owner."""
    with pytest.raises(ValidationError, match="sarathi_owner"):
        Settings(
            database_url="postgresql+psycopg://sarathi_owner:pw@127.0.0.1:5432/sarathi",
        )


@pytest.mark.unit
def test_rejects_non_loopback_host() -> None:
    """Backend must stay bound to loopback only."""
    with pytest.raises(ValidationError, match="loopback"):
        Settings(
            app_host="0.0.0.0",
            database_url="postgresql+psycopg://sarathi_app:pw@127.0.0.1:5432/sarathi",
        )


@pytest.mark.unit
def test_gemini_blocked_in_live_mode() -> None:
    """Gemini free tier must fail closed if APP_MODE=live or ALLOW_LIVE_CONNECTORS=true."""
    with pytest.raises(ValidationError, match="synthetic fixture mode"):
        Settings(
            app_mode="live",
            llm_provider="gemini",
            database_url="postgresql+psycopg://sarathi_app:pw@127.0.0.1:5432/sarathi",
        )

    with pytest.raises(ValidationError, match="synthetic fixture mode"):
        Settings(
            app_mode="fixture",
            allow_live_connectors=True,
            llm_provider="gemini",
            database_url="postgresql+psycopg://sarathi_app:pw@127.0.0.1:5432/sarathi",
        )


@pytest.mark.unit
def test_no_admin_credentials_in_backend_env() -> None:
    """Process environment and loaded settings must never contain postgres_admin."""
    for key, val in os.environ.items():
        if "DATABASE" in key.upper() or "POSTGRES" in key.upper():
            assert "postgres_admin" not in val


@pytest.mark.unit
def test_secret_api_key_never_exposed_in_health_or_repr() -> None:
    """GEMINI_API_KEY must never appear in health endpoints or Settings repr."""
    fake_secret = "AIzaSyTestSecretShouldNeverLeak12345"
    cfg = Settings(
        database_url="postgresql+psycopg://sarathi_app:pw@127.0.0.1:5432/sarathi",
        llm_provider="gemini",
        gemini_api_key=SecretStr(fake_secret),
    )
    assert fake_secret not in repr(cfg)

    client = TestClient(create_app(cfg))
    live_resp = client.get("/health/live")
    assert live_resp.status_code == 200
    assert fake_secret not in live_resp.text


@pytest.mark.unit
def test_cors_allows_localhost_and_blocks_untrusted_origin() -> None:
    """Explicit localhost CORS origins are allowed; untrusted origins are not."""
    cfg = Settings(
        database_url="postgresql+psycopg://sarathi_app:pw@127.0.0.1:5432/sarathi",
    )
    client = TestClient(create_app(cfg))

    allowed = client.options(
        "/health/live",
        headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "GET"},
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    blocked = client.options(
        "/health/live",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in blocked.headers


@pytest.mark.integration
def test_health_ready_against_real_postgresql() -> None:
    """Verify real PostgreSQL connectivity, pgvector extension, and restricted sarathi_app role."""
    cfg = get_settings()
    client = TestClient(create_app(cfg))

    resp = client.get("/health/ready")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ready"
    assert body["hardware_profile"] == "C_ULTRA_LITE"
    assert body["database"]["connected"] is True
    assert body["database"]["pgvector_installed"] is True
    assert body["database"]["pgvector_version"] == "0.8.6"
    assert body["database"]["runtime_role"] == "sarathi_app"
    assert body["database"]["role_is_safe"] is True
    assert body["llm"]["provider"] == "gemini"
    assert body["llm"]["synthetic_only_guard"] is True
    if cfg.gemini_api_key and cfg.gemini_api_key.get_secret_value().strip():
        assert cfg.gemini_api_key.get_secret_value() not in resp.text
