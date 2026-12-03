"""PostgreSQL + pgvector connectivity and runtime role security verification."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class DatabaseHealth:
    """Result of probing PostgreSQL, pgvector, and runtime role privileges."""

    connected: bool
    pgvector_installed: bool
    pgvector_version: str | None
    runtime_role: str | None
    role_is_safe: bool
    detail: str


def build_engine(database_url: str) -> Engine:
    """Create a conservative SQLAlchemy engine for the local 8 GB RAM profile."""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
    )


def check_database_health(engine: Engine) -> DatabaseHealth:
    """Verify PostgreSQL connectivity, vector extension, and restricted runtime role."""
    try:
        with engine.connect() as conn:
            ext_row = conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).fetchone()
            role_row = conn.execute(
                text(
                    """
                    SELECT
                        current_user,
                        r.rolsuper,
                        r.rolbypassrls,
                        r.rolcreatedb,
                        r.rolcreaterole,
                        (d.datdba = r.oid) AS is_db_owner
                    FROM pg_roles r
                    CROSS JOIN pg_database d
                    WHERE r.rolname = current_user
                      AND d.datname = current_database()
                    """
                )
            ).fetchone()
    except Exception as exc:
        return DatabaseHealth(
            connected=False,
            pgvector_installed=False,
            pgvector_version=None,
            runtime_role=None,
            role_is_safe=False,
            detail=f"Database connection failed: {type(exc).__name__}",
        )

    pgvector_version = ext_row[0] if ext_row else None
    pgvector_installed = pgvector_version is not None

    if role_row is None:
        return DatabaseHealth(
            connected=True,
            pgvector_installed=pgvector_installed,
            pgvector_version=pgvector_version,
            runtime_role=None,
            role_is_safe=False,
            detail="Could not resolve current_user role metadata",
        )

    role_name, is_super, bypass_rls, create_db, create_role, is_db_owner = role_row
    role_is_safe = not any([is_super, bypass_rls, create_db, create_role, is_db_owner])

    if not pgvector_installed:
        detail = "pgvector extension is not installed in database"
    elif not role_is_safe:
        detail = f"Runtime role '{role_name}' has elevated privileges"
    else:
        detail = "PostgreSQL + pgvector ready with restricted runtime role"

    return DatabaseHealth(
        connected=True,
        pgvector_installed=pgvector_installed,
        pgvector_version=pgvector_version,
        runtime_role=role_name,
        role_is_safe=role_is_safe,
        detail=detail,
    )
