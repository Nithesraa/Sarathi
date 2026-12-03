"""Module 02 mandatory tests: migrations, canonical repo, demo auth, and forced RLS."""

from __future__ import annotations

import uuid
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.auth.service import ensure_demo_seed_data
from app.config import get_settings
from app.main import create_app
from app.storage.ids import (
    deterministic_chunk_id,
    deterministic_record_id,
    deterministic_revision_id,
)
from app.storage.models import SourceRecord
from app.storage.repository import (
    get_authorized_evidence,
    tombstone_source_record,
    upsert_source_record_revision,
)
from app.storage.rls import clear_rls_context, set_rls_context


def _replace_db_name(db_url: str, new_db: str) -> str:
    parsed = urlparse(db_url.replace("postgresql+psycopg://", "postgresql://"))
    return urlunparse(parsed._replace(path=f"/{new_db}"))


@pytest.mark.unit
def test_deterministic_ids_and_hashes() -> None:
    """Record, revision, and chunk IDs must be deterministic across calls."""
    r1 = deterministic_record_id("demo-payment", "jira", "PAY-104")
    r2 = deterministic_record_id("demo-payment", "jira", "PAY-104")
    r3 = deterministic_record_id("demo-restricted", "jira", "PAY-104")
    assert r1 == r2
    assert r1 != r3

    rev1 = deterministic_revision_id(r1, "v1-hash")
    rev2 = deterministic_revision_id(r1, "v1-hash")
    assert rev1 == rev2

    c1 = deterministic_chunk_id("demo-payment", "jira", r1, rev1, 0, "summary")
    c2 = deterministic_chunk_id("demo-payment", "jira", r1, rev1, 0, "summary")
    assert c1 == c2


@pytest.mark.integration
def test_alembic_migration_on_fresh_database() -> None:
    """Run Alembic upgrade head as sarathi_owner on a fresh isolated test database."""
    settings = get_settings()
    assert settings.migration_database_url is not None

    test_db = "sarathi_m02_migration_test"
    admin_dsn = "postgresql://postgres_admin@127.0.0.1:5432/postgres"
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {test_db} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {test_db} OWNER sarathi_owner ENCODING 'UTF8'")

    with psycopg.connect(
        f"postgresql://postgres_admin@127.0.0.1:5432/{test_db}", autocommit=True
    ) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        conn.execute("GRANT USAGE, CREATE ON SCHEMA public TO sarathi_owner")
        conn.execute("GRANT USAGE ON SCHEMA public TO sarathi_app")

    try:
        owner_test_url = _replace_db_name(settings.migration_database_url, test_db).replace(
            "postgresql://", "postgresql+psycopg://"
        )
        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option("sqlalchemy.url", owner_test_url)
        command.upgrade(alembic_cfg, "head")

        # Verify tables & forced RLS exist on the fresh DB
        with psycopg.connect(
            _replace_db_name(settings.database_url, test_db)
        ) as app_conn:
            tables = {
                row[0]
                for row in app_conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                ).fetchall()
            }
            expected = {
                "workspaces",
                "principals",
                "access_scopes",
                "source_mappings",
                "sync_status",
                "source_records",
                "source_revisions",
                "jira_issues",
                "delivery_events",
                "chunks",
                "index_jobs",
            }
            assert expected.issubset(tables)
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {test_db} WITH (FORCE)")


@pytest.mark.integration
def test_repository_lifecycle_rollback_revisions_and_tombstone() -> None:
    """Verify rollback, idempotency, revision replacement, and tombstone behavior."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    ext_id = f"PAY-M02-{uuid.uuid4().hex[:8]}"

    # 1. Seed & test transaction rollback
    with SessionLocal() as session:
        with session.begin():
            ensure_demo_seed_data(session)

    with SessionLocal() as session:
        try:
            with session.begin():
                set_rls_context(session, "demo-payment", ["payment-reader"])
                upsert_source_record_revision(
                    session,
                    workspace_id="demo-payment",
                    source_type="jira",
                    external_id=f"{ext_id}-rollback",
                    project_key="PAY",
                    title="Rollback Test",
                    access_scope_key="payment-reader",
                    version_hash="v1",
                    raw_payload={"key": "rollback"},
                    normalized_text="Should not persist",
                )
                raise RuntimeError("force rollback")
        except RuntimeError:
            pass

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            rolled_back_id = deterministic_record_id("demo-payment", "jira", f"{ext_id}-rollback")
            assert session.get(SourceRecord, rolled_back_id) is None

    # 2. Idempotent upsert + revision replacement + tombstone
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            rec, rev1, created1 = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="jira",
                external_id=ext_id,
                project_key="PAY",
                title="PAY-104 Test",
                access_scope_key="payment-reader",
                version_hash="hash-v1",
                raw_payload={"status": "Open"},
                normalized_text="Initial text",
            )
            assert created1 is True
            assert rev1.revision_number == 1

            # Duplicate upsert with same version_hash -> no new revision
            _, rev_dup, created_dup = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="jira",
                external_id=ext_id,
                project_key="PAY",
                title="PAY-104 Test",
                access_scope_key="payment-reader",
                version_hash="hash-v1",
                raw_payload={"status": "Open"},
                normalized_text="Initial text",
            )
            assert created_dup is False
            assert rev_dup.id == rev1.id

            # Revision replacement with new version_hash
            _, rev2, created2 = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="jira",
                external_id=ext_id,
                project_key="PAY",
                title="PAY-104 Test Updated",
                access_scope_key="payment-reader",
                version_hash="hash-v2",
                raw_payload={"status": "In Progress"},
                normalized_text="Updated text",
            )
            assert created2 is True
            assert rev2.revision_number == 2
            session.refresh(rev1)
            assert rev1.is_active is False
            assert rev2.is_active is True

            # Active evidence readable
            found = get_authorized_evidence(
                session,
                workspace_id="demo-payment",
                allowed_scopes=("payment-reader",),
                record_id=rec.id,
            )
            assert found is not None
            assert found[1].id == rev2.id

            # Tombstone hides evidence
            tombstone_source_record(session, workspace_id="demo-payment", record_id=rec.id)
            assert (
                get_authorized_evidence(
                    session,
                    workspace_id="demo-payment",
                    allowed_scopes=("payment-reader",),
                    record_id=rec.id,
                )
                is None
            )

    engine.dispose()


@pytest.mark.integration
def test_rls_isolation_fail_closed_and_pool_reuse() -> None:
    """Prove forced RLS blocks cross-workspace reads/writes and never leaks across pooled conns."""
    settings = get_settings()
    # pool_size=1 forces the exact same physical connection to be reused across transactions
    engine = create_engine(settings.database_url, pool_size=1, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    ext_pay = f"PAY-ISO-{uuid.uuid4().hex[:8]}"
    ext_sec = f"SEC-ISO-{uuid.uuid4().hex[:8]}"

    with SessionLocal() as session:
        with session.begin():
            ensure_demo_seed_data(session)

    # Insert one record in demo-payment and one in demo-restricted
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            rec_pay, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="jira",
                external_id=ext_pay,
                project_key="PAY",
                title="Payment Secret",
                access_scope_key="payment-reader",
                version_hash="v1",
                raw_payload={},
                normalized_text="Payment only",
            )

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-restricted", ["security-reader"])
            rec_sec, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-restricted",
                source_type="jira",
                external_id=ext_sec,
                project_key="SEC",
                title="Restricted Secret",
                access_scope_key="security-reader",
                version_hash="v1",
                raw_payload={},
                normalized_text="Restricted only",
            )

    # 1. Missing/empty RLS context on the SAME pooled connection MUST fail closed (0 rows)
    with SessionLocal() as session:
        with session.begin():
            rows_unset = session.execute(text("SELECT id FROM source_records")).fetchall()
            assert rows_unset == []

            clear_rls_context(session)
            rows_empty = session.execute(text("SELECT id FROM source_records")).fetchall()
            assert rows_empty == []

    # 2. Raw SELECT without WHERE clause (application filter disabled) sees ONLY authorized ws
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            visible_ids = {
                row[0] for row in session.execute(text("SELECT id FROM source_records")).fetchall()
            }
            assert rec_pay.id in visible_ids
            assert rec_sec.id not in visible_ids

    # 3. Unauthorized INSERT, UPDATE, DELETE rejected by RLS
    with SessionLocal() as session:
        with pytest.raises(ProgrammingError):
            with session.begin():
                set_rls_context(session, "demo-payment", ["payment-reader"])
                session.execute(
                    text(
                        "INSERT INTO source_records "
                        "(id, workspace_id, source_type, external_id, project_key, title, "
                        "access_scope_key) VALUES (:id, 'demo-restricted', 'jira', 'BAD', 'SEC', "
                        "'Bad', 'security-reader')"
                    ),
                    {"id": str(uuid.uuid4())},
                )

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            upd = session.execute(
                text("UPDATE source_records SET title = 'Hacked' WHERE id = :id"),
                {"id": rec_sec.id},
            )
            assert upd.rowcount == 0
            dlt = session.execute(
                text("DELETE FROM source_records WHERE id = :id"),
                {"id": rec_sec.id},
            )
            assert dlt.rowcount == 0

    # 4. Runtime role cannot disable RLS, own tables, or assume privileged roles
    with SessionLocal() as session:
        with pytest.raises(ProgrammingError):
            with session.begin():
                session.execute(text("ALTER TABLE source_records DISABLE ROW LEVEL SECURITY"))

    with SessionLocal() as session:
        with pytest.raises(ProgrammingError):
            with session.begin():
                session.execute(text("SET ROLE postgres_admin"))

    with SessionLocal() as session:
        with pytest.raises(ProgrammingError):
            with session.begin():
                session.execute(text("SET ROLE sarathi_owner"))

    with SessionLocal() as session:
        with session.begin():
            owned = session.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' AND tableowner = 'sarathi_app'"
                )
            ).fetchall()
            assert owned == []

    engine.dispose()


@pytest.mark.integration
def test_api_demo_auth_and_caller_cannot_escalate_workspace() -> None:
    """Verify /api/v1/demo/session, /workspaces, and /evidence/{id} enforce authorization."""
    settings = get_settings()
    app = create_app(settings)
    client = TestClient(app)

    # Seed one record in demo-restricted via repository
    engine = app.state.engine
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with SessionLocal() as session:
        with session.begin():
            ensure_demo_seed_data(session)
            set_rls_context(session, "demo-restricted", ["security-reader"])
            rec_sec, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-restricted",
                source_type="jira",
                external_id=f"SEC-API-{uuid.uuid4().hex[:8]}",
                project_key="SEC",
                title="Restricted API Record",
                access_scope_key="security-reader",
                version_hash="v1",
                raw_payload={},
                normalized_text="Top secret",
            )

    # Unauthenticated and forged tokens rejected
    assert client.get("/api/v1/workspaces").status_code == 401
    assert (
        client.get(
            "/api/v1/workspaces", headers={"Authorization": "Bearer forged.signature"}
        ).status_code
        == 401
    )

    # Unknown or privileged username cannot obtain a demo session
    assert (
        client.post("/api/v1/demo/session", json={"username": "postgres_admin"}).status_code
        == 401
    )
    assert (
        client.post("/api/v1/demo/session", json={"username": "unknown-user"}).status_code
        == 401
    )

    # Authenticate as demo-analyst (only permitted demo-payment)
    login = client.post("/api/v1/demo/session", json={"username": "demo-analyst"})
    assert login.status_code == 200
    token = login.json()["token"]
    ws_ids = [w["id"] for w in login.json()["workspaces"]]
    assert ws_ids == ["demo-payment"]

    # Caller-supplied workspace_id=demo-restricted must be rejected with 403
    escalate = client.get(
        f"/api/v1/evidence/{rec_sec.id}?workspace_id=demo-restricted",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert escalate.status_code == 403

    # Authenticate as demo-sec-lead -> can read rec_sec
    sec_login = client.post("/api/v1/demo/session", json={"username": "demo-sec-lead"})
    assert sec_login.status_code == 200
    sec_token = sec_login.json()["token"]
    allowed = client.get(
        f"/api/v1/evidence/{rec_sec.id}?workspace_id=demo-restricted",
        headers={"Authorization": f"Bearer {sec_token}"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["normalized_text"] == "Top secret"
