"""Pytest configuration: isolate all backend tests from the live demonstration database."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv

from app.config import PROJECT_ROOT, get_settings

TEST_DB_NAME = "sarathi_test"


def _replace_db_name(db_url: str, new_db: str) -> str:
    parsed = urlparse(db_url.replace("postgresql+psycopg://", "postgresql://"))
    return urlunparse(parsed._replace(path=f"/{new_db}"))


def _ensure_isolated_test_db() -> None:
    load_dotenv(PROJECT_ROOT / ".env")
    app_url = os.environ.get("DATABASE_URL", "").strip()
    owner_url = os.environ.get("MIGRATION_DATABASE_URL", "").strip()
    if not app_url or not owner_url:
        return

    test_app_url = _replace_db_name(app_url, TEST_DB_NAME).replace(
        "postgresql://", "postgresql+psycopg://"
    )
    test_owner_url = _replace_db_name(owner_url, TEST_DB_NAME).replace(
        "postgresql://", "postgresql+psycopg://"
    )

    admin_dsn = "postgresql://postgres_admin@127.0.0.1:5432/postgres"
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,)
        ).fetchone()
        if not exists:
            conn.execute(f"CREATE DATABASE {TEST_DB_NAME} OWNER sarathi_owner ENCODING 'UTF8'")

    with psycopg.connect(
        f"postgresql://postgres_admin@127.0.0.1:5432/{TEST_DB_NAME}", autocommit=True
    ) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO sarathi_owner")
        conn.execute("GRANT USAGE ON SCHEMA public TO sarathi_app")

    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", test_owner_url)
    command.upgrade(alembic_cfg, "head")

    os.environ["DATABASE_URL"] = test_app_url
    os.environ["MIGRATION_DATABASE_URL"] = test_owner_url
    get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def isolate_test_database() -> None:
    """Route all pytest sessions to sarathi_test so the live demo DB is never contaminated."""
    _ensure_isolated_test_db()
