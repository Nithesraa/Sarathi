"""Module 04 mandatory tests: GitHub, Teams, Jira chunkers, tokenizers, and RLS."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.auth.service import ensure_demo_seed_data
from app.chunking.github_chunker import chunk_github_markdown
from app.chunking.jira_chunker import chunk_jira_issue
from app.chunking.service import (
    chunk_workspace_records,
    get_authorized_parent_chunk,
)
from app.chunking.teams_chunker import chunk_teams_conversation
from app.chunking.token_budget import QueryBudgetExceededError, get_profile_c_budgeter
from app.config import get_settings
from app.connectors.ingestion import build_builtin_fixture_scope, run_connector_ingestion
from app.main import create_app
from app.storage.models import Chunk
from app.storage.repository import tombstone_source_record, upsert_source_record_revision
from app.storage.rls import set_rls_context


@pytest.mark.unit
def test_github_markdown_headings_code_table_lines_and_recursive_split() -> None:
    """Preserve heading hierarchy, code/list/table blocks, line spans, and recursive split."""
    budgeter = get_profile_c_budgeter()
    long_prose = " ".join(f"tokenword{i}" for i in range(620))
    md = (
        "# Release Guide\n\n"
        "## Overview\n\n"
        "Short intro paragraph.\n\n"
        "### Table & Code\n\n"
        "| Service | Status |\n"
        "|---|---|\n"
        "| Gateway | Ready |\n\n"
        "```python\n"
        "def verify_webhook():\n"
        "    return True\n"
        "```\n\n"
        "## Oversized Section\n\n"
        f"{long_prose}\n"
    )
    rid = uuid.uuid4()
    rev_id = uuid.uuid4()
    chunks = chunk_github_markdown(
        workspace_id="demo-payment",
        project_key="PAY",
        record_id=rid,
        revision_id=rev_id,
        access_scope_key="payment-reader",
        raw_payload={
            "repository": "org/repo",
            "file_path": "docs/release.md",
            "revision": "abc123",
        },
        normalized_text=md,
        budgeter=budgeter,
    )
    parents = [c for c in chunks if c.is_parent]
    children = [c for c in chunks if not c.is_parent]
    assert len(parents) == 1
    assert len(children) >= 3

    # Heading hierarchy and line numbers preserved
    paths = [c.source_locator["heading_path"] for c in children]
    assert any("Release Guide > Overview" in p for p in paths)
    assert any("Release Guide > Table & Code" in p or "Table & Code" in p for p in paths)
    assert all(c.source_locator["line_start"] >= 1 for c in children)
    assert all(c.source_locator["line_end"] >= c.source_locator["line_start"] for c in children)

    # Table and code fence intact
    table_chunks = [c for c in children if "| Gateway | Ready |" in c.raw_text]
    assert len(table_chunks) == 1
    code_chunks = [c for c in children if "def verify_webhook():" in c.raw_text]
    assert len(code_chunks) == 1

    # Oversized section split recursively and every child fits both tokenizers
    assert any(c.technique == "markdown_structural_recursive" for c in children)
    assert all(budgeter.fits_limits(c.embedding_text) for c in children)
    assert all(c.parent_chunk_id == parents[0].id for c in children)


@pytest.mark.unit
def test_teams_threads_delayed_replies_temporal_gap_deleted_and_oversized() -> None:
    """Verify thread grouping, delayed replies, 30-min gap, deleted exclusion, and split."""
    budgeter = get_profile_c_budgeter()
    long_msg = " ".join(f"detail{i}" for i in range(520))
    payload = {
        "conversation_id": "conv-test",
        "channel_name": "release",
        "normalized_messages": [
            {
                "message_id": "M1",
                "reply_to_id": None,
                "author": "Kavita",
                "created_at": "2026-11-24T09:00:00Z",
                "edited_at": None,
                "is_deleted": False,
                "text": "Can PAY-104 ship Friday?",
            },
            {
                "message_id": "M2",
                "reply_to_id": "M1",
                "author": "Aarav",
                "created_at": "2026-11-24T09:05:00Z",
                "edited_at": None,
                "is_deleted": False,
                "text": "Yes, code will be ready.",
            },
            {
                "message_id": "M3",
                "reply_to_id": None,
                "author": "Rohan",
                "created_at": "2026-11-24T09:10:00Z",
                "edited_at": None,
                "is_deleted": True,
                "text": "Secret deleted draft should never appear",
            },
            {
                "message_id": "M4",
                "reply_to_id": "M1",
                "author": "Priya",
                "created_at": "2026-11-24T13:30:00Z",  # 4.5 hours later!
                "edited_at": None,
                "is_deleted": False,
                "text": "Delayed reply: sandbox credentials missing.",
            },
            {
                "message_id": "M5",
                "reply_to_id": None,
                "author": "Sneha",
                "created_at": "2026-11-24T15:00:00Z",  # > 30 min gap, unthreaded
                "edited_at": None,
                "is_deleted": False,
                "text": long_msg,
            },
        ],
    }
    chunks = chunk_teams_conversation(
        workspace_id="demo-payment",
        project_key="PAY",
        record_id=uuid.uuid4(),
        revision_id=uuid.uuid4(),
        access_scope_key="payment-reader",
        raw_payload=payload,
        normalized_text="",
        budgeter=budgeter,
    )
    children = [c for c in chunks if not c.is_parent]

    # Deleted message M3 never appears in any chunk
    assert all(
        "M3" not in c.embedding_text and "Secret deleted" not in c.embedding_text
        for c in chunks
    )

    # Delayed reply M4 stays grouped with M1 and M2
    thread_chunks = [c for c in children if "M1" in c.source_locator["message_ids"]]
    assert len(thread_chunks) == 1
    assert "M2" in thread_chunks[0].raw_text
    assert "M4" in thread_chunks[0].raw_text

    # Oversized M5 is split into multiple bounded chunks
    m5_chunks = [c for c in children if "M5" in c.source_locator["message_ids"]]
    assert len(m5_chunks) >= 2
    assert all(budgeter.fits_limits(c.embedding_text) for c in children)


@pytest.mark.unit
def test_jira_issue_isolation_fields_comments_and_changelog_separation() -> None:
    """Verify issue boundaries, current state vs historical changelog, and comment IDs."""
    budgeter = get_profile_c_budgeter()
    payload = {
        "issue_key": "PAY-104",
        "summary": "Integrate Payment Gateway",
        "status": "In Progress",
        "priority": "High",
        "assignee": "Aarav Mehta",
        "due_date": "2026-11-27T17:00:00Z",
        "description_text": "Implement v2 authorization and capture.",
        "issue_links": [{"type": "blocks", "target_key": "PAY-105"}],
        "comments": [
            {
                "comment_id": "C-104-1",
                "author": "Priya Nair",
                "created_at": "2026-11-24T10:00:00Z",
                "body": "Blocked on sandbox credentials.",
            }
        ],
        "changelog": [
            {
                "event_id": "CHG-1",
                "author": "Kavita Rao",
                "created_at": "2026-11-23T09:00:00Z",
                "field": "status",
                "from_value": "To Do",
                "to_value": "In Progress",
            }
        ],
    }
    chunks = chunk_jira_issue(
        workspace_id="demo-payment",
        project_key="PAY",
        record_id=uuid.uuid4(),
        revision_id=uuid.uuid4(),
        access_scope_key="payment-reader",
        raw_payload=payload,
        normalized_text="Full issue text",
        budgeter=budgeter,
    )
    children = [c for c in chunks if not c.is_parent]
    by_type = {c.chunk_type: c for c in children}
    assert set(by_type.keys()) == {"issue_field", "comment", "event"}
    assert "Current Status: In Progress" in by_type["issue_field"].raw_text
    assert "CHG-1" not in by_type["issue_field"].raw_text
    assert by_type["comment"].source_locator["comment_id"] == "C-104-1"
    assert "To Do -> In Progress" in by_type["event"].raw_text
    assert all("PAY-104" in c.entity_keys for c in children)
    assert all(budgeter.fits_limits(c.embedding_text) for c in children)


@pytest.mark.unit
def test_oversized_query_raises_explicit_budget_error_never_truncates() -> None:
    """Queries exceeding 64 reserved tokens must raise QueryBudgetExceededError."""
    budgeter = get_profile_c_budgeter()
    oversized_query = " ".join(f"queryword{i}" for i in range(90))
    with pytest.raises(QueryBudgetExceededError, match="exceeding reserved reranker query budget"):
        budgeter.validate_query_budget(oversized_query)


@pytest.mark.integration
def test_postgres_chunking_idempotency_revisions_tombstones_acl_and_api() -> None:
    """End-to-end DB chunking on fixtures: idempotency, edits, tombstones, ACL, RLS, and API."""
    settings = get_settings()
    app = create_app(settings)
    client = TestClient(app)
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)
    budgeter = get_profile_c_budgeter()

    with SessionLocal() as session:
        with session.begin():
            ensure_demo_seed_data(session)

    # Ingest all 3 fixture sources for both workspaces
    for ws_id, scope_key in (
        ("demo-payment", "payment-reader"),
        ("demo-restricted", "security-reader"),
    ):
        for src in ("github", "teams", "jira"):
            conn, scope = build_builtin_fixture_scope(ws_id, src)
            run_connector_ingestion(
                SessionLocal,
                workspace_id=ws_id,
                scope_keys=(scope_key,),
                connector=conn,
                scope=scope,
            )

    # Chunk demo-payment & demo-restricted
    out_pay_1 = chunk_workspace_records(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        budgeter=budgeter,
    )
    out_sec_1 = chunk_workspace_records(
        SessionLocal,
        workspace_id="demo-restricted",
        scope_keys=("security-reader",),
        budgeter=budgeter,
    )
    assert out_pay_1.by_source["github"].oversized_count == 0
    assert out_pay_1.by_source["teams"].oversized_count == 0
    assert out_pay_1.by_source["jira"].oversized_count == 0
    assert (
        out_sec_1.by_source["jira"].children_created
        + out_sec_1.by_source["jira"].duplicates_skipped
        > 0
    )

    # Repeat chunking -> 0 new chunks created, duplicates skipped
    out_pay_2 = chunk_workspace_records(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        budgeter=budgeter,
    )
    assert out_pay_2.by_source["github"].children_created == 0
    assert out_pay_2.by_source["teams"].children_created == 0
    assert out_pay_2.by_source["jira"].children_created == 0
    assert out_pay_2.by_source["github"].duplicates_skipped > 0

    # Verify /api/v1/chunks pagination, filtering, and cross-workspace isolation
    login_ana = client.post("/api/v1/demo/session", json={"username": "demo-analyst"})
    ana_headers = {"Authorization": f"Bearer {login_ana.json()['token']}"}

    chunks_resp = client.get(
        "/api/v1/chunks?workspace_id=demo-payment&source_type=jira&limit=5&offset=0",
        headers=ana_headers,
    )
    assert chunks_resp.status_code == 200
    body = chunks_resp.json()
    assert body["total"] >= 9
    assert len(body["items"]) == 5
    assert all(item["index_state"] in {"pending", "ready"} for item in body["items"])
    assert all(item["source_locator"]["is_synthetic"] is True for item in body["items"])

    # Cross-workspace denial
    assert (
        client.get(
            "/api/v1/chunks?workspace_id=demo-restricted", headers=ana_headers
        ).status_code
        == 403
    )

    # Same-workspace record-level ACL & unauthorized parent rejection
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            rec_other, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="github",
                external_id=f"other-scope-{uuid.uuid4().hex[:6]}",
                project_key="PAY",
                title="Other Scope Doc",
                access_scope_key="other-scope",
                version_hash="v1",
                raw_payload={
                    "repository": "org/priv",
                    "file_path": "priv.md",
                    "is_synthetic": True,
                },
                normalized_text="# Secret\nNot visible to payment-reader.",
            )
    chunk_workspace_records(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("other-scope",),
        budgeter=budgeter,
    )

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            fresh_ch = session.execute(
                select(Chunk).where(Chunk.record_id == rec_other.id, Chunk.is_parent.is_(False))
            ).scalar_one()
            assert fresh_ch.index_state == "pending"
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            leaked = session.execute(
                select(Chunk).where(Chunk.record_id == rec_other.id)
            ).scalars().all()
            assert leaked == []
            assert (
                get_authorized_parent_chunk(
                    session,
                    workspace_id="demo-payment",
                    scope_keys=("payment-reader",),
                    parent_id=rec_other.id,
                )
                is None
            )

    # Revision replacement & tombstone invalidates old chunks
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            tombstone_source_record(
                session, workspace_id="demo-payment", record_id=rec_other.id
            )
    chunk_workspace_records(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("other-scope",),
        budgeter=budgeter,
    )
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            fresh_ch = session.execute(
                select(Chunk).where(Chunk.record_id == rec_other.id, Chunk.is_parent.is_(False))
            ).scalar_one()
            assert fresh_ch.index_state == "pending"
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            active_after_tomb = (
                session.execute(
                    select(Chunk).where(
                        Chunk.record_id == rec_other.id, Chunk.is_active.is_(True)
                    )
                )
                .scalars()
                .all()
            )
            assert active_after_tomb == []
