"""Module 03 mandatory tests: GitHub, Teams, Jira adapters, fixtures, errors, and isolation."""

from __future__ import annotations

import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.auth.service import ensure_demo_seed_data
from app.config import get_settings
from app.connectors.base import ConnectorError, ConnectorResult, NormalizedRecordInput
from app.connectors.github import GitHubFixtureConnector, GitHubLiveConnector
from app.connectors.ingestion import run_connector_ingestion
from app.connectors.jira import JiraFixtureConnector, JiraLiveConnector
from app.connectors.teams import TeamsFixtureConnector, TeamsLiveConnector
from app.main import create_app
from app.storage.models import (
    AccessScope,
    DeliveryEvent,
    JiraIssueState,
    SourceRecord,
    SourceRevision,
    SyncStatus,
    Workspace,
)
from app.storage.rls import set_rls_context


@pytest.mark.integration
def test_full_three_source_fixture_ingestion_and_idempotency() -> None:
    """Ingest GitHub, Teams, and Jira fixtures via API; verify counts and no duplicates."""
    settings = get_settings()
    app = create_app(settings)
    client = TestClient(app)

    login = client.post("/api/v1/demo/session", json={"username": "demo-analyst"})
    assert login.status_code == 200
    token = login.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # First ingestion
    resp1 = client.post(
        "/api/v1/ingestions",
        headers=headers,
        json={"workspace_id": "demo-payment", "source_types": ["github", "teams", "jira"]},
    )
    assert resp1.status_code == 202, resp1.text
    jobs1 = {j["source_type"]: j for j in resp1.json()["jobs"]}
    assert jobs1["github"]["total_records"] == 6
    assert jobs1["teams"]["total_records"] == 3
    assert jobs1["jira"]["total_records"] == 9
    assert all(j["is_synthetic"] is True for j in jobs1.values())

    # Poll persisted job status
    job_poll = client.get(
        f"/api/v1/jobs/{jobs1['jira']['job_id']}?workspace_id=demo-payment",
        headers=headers,
    )
    assert job_poll.status_code == 200
    assert job_poll.json()["status"] == "completed"
    assert job_poll.json()["processed_items"] == 9

    # Repeat ingestion must create 0 new revisions and 0 duplicate records
    resp2 = client.post(
        "/api/v1/ingestions",
        headers=headers,
        json={"workspace_id": "demo-payment", "source_types": ["github", "teams", "jira"]},
    )
    assert resp2.status_code == 202
    jobs2 = {j["source_type"]: j for j in resp2.json()["jobs"]}
    assert jobs2["github"]["new_revisions"] == 0
    assert jobs2["teams"]["new_revisions"] == 0
    assert jobs2["jira"]["new_revisions"] == 0

    # Verify /api/v1/sources counts
    src_resp = client.get("/api/v1/sources?workspace_id=demo-payment", headers=headers)
    assert src_resp.status_code == 200
    by_src = {s["source_type"]: s for s in src_resp.json()}
    assert by_src["github"]["record_count"] == 6
    assert by_src["teams"]["record_count"] == 3
    assert by_src["jira"]["record_count"] == 9
    assert by_src["github"]["mode"] == "fixture"

    # Verify Teams HTML cleaning + reply preservation + Jira state vs changelog separation
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            active_recs = (
                session.execute(
                    select(SourceRecord).where(SourceRecord.is_deleted.is_(False))
                )
                .scalars()
                .all()
            )
            gh_fixture = [
                r
                for r in active_recs
                if r.source_type == "github"
                and r.external_id.startswith("sarathi-demo/payment-gateway:")
            ]
            teams_fixture = [r for r in active_recs if r.source_type == "teams"]
            jira_fixture = [
                r
                for r in active_recs
                if r.source_type == "jira" and r.external_id.startswith("PAY-1")
                and len(r.external_id) == 7
            ]
            assert len(gh_fixture) == 6
            assert len(teams_fixture) == 3
            assert len(jira_fixture) == 9

            teams_rec = session.execute(
                select(SourceRecord).where(
                    SourceRecord.source_type == "teams",
                    SourceRecord.external_id == "conv-pay-release",
                )
            ).scalar_one()
            teams_rev = session.get(SourceRevision, teams_rec.current_revision_id)
            assert teams_rev is not None
            assert "@Kavita Rao" in teams_rev.normalized_text
            assert "(T2 (reply to T1))" in teams_rev.normalized_text
            assert "[Message deleted]" in teams_rev.normalized_text
            assert "<p>" not in teams_rev.normalized_text
            assert "<p>" in teams_rev.raw_payload["messages"][0]["body_html"]

            jira_state = session.execute(
                select(JiraIssueState).where(JiraIssueState.issue_key == "PAY-104")
            ).scalar_one()
            assert jira_state.status == "In Progress"
            assert jira_state.assignee == "Aarav Mehta"

            events = (
                session.execute(
                    select(DeliveryEvent).where(DeliveryEvent.issue_key == "PAY-104")
                )
                .scalars()
                .all()
            )
            assert len(events) == 3  # 1 comment + 2 changelog events


@pytest.mark.integration
def test_edit_creates_revision_and_deletion_creates_tombstone(tmp_path: Path) -> None:
    """Editing a file creates revision 2; removing it in authoritative snapshot tombstones it."""
    settings = get_settings()
    app = create_app(settings)
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)

    with SessionLocal() as session:
        with session.begin():
            ensure_demo_seed_data(session)

    ws_dir = tmp_path / "gh_edit_test"
    ws_dir.mkdir()
    doc1 = ws_dir / "a.md"
    doc2 = ws_dir / "b.md"
    doc1.write_text("# Doc A\nInitial content.", encoding="utf-8")
    doc2.write_text("# Doc B\nTemporary doc.", encoding="utf-8")

    repo_name = f"sarathi-demo/edit-test-{uuid.uuid4().hex[:8]}"
    conn = GitHubFixtureConnector(is_builtin_fixture=True)
    scope = {
        "workspace_id": "demo-payment",
        "access_scope_key": "payment-reader",
        "project_key": "PAY",
        "repository": repo_name,
        "root_dir": ws_dir,
    }
    out1 = run_connector_ingestion(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        connector=conn,
        scope=scope,
    )
    assert out1.total_records == 2

    # Edit doc1 and delete doc2
    doc1.write_text("# Doc A\nUpdated content v2.", encoding="utf-8")
    doc2.unlink()

    out2 = run_connector_ingestion(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        connector=conn,
        scope=scope,
    )
    assert out2.total_records == 1
    assert out2.new_revisions == 1
    assert out2.tombstoned_records >= 1


@pytest.mark.unit
def test_malformed_utf8_oversized_and_path_traversal_rejected(tmp_path: Path) -> None:
    """Reject malformed JSON, invalid UTF-8, oversized files, and path traversal."""
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ConnectorError, match="Malformed"):
        TeamsFixtureConnector().fetch(
            {
                "workspace_id": "demo-payment",
                "access_scope_key": "payment-reader",
                "file_path": bad_json,
                "allowed_root": tmp_path,
            }
        )

    with pytest.raises(ConnectorError, match="Malformed"):
        JiraFixtureConnector().fetch(
            {
                "workspace_id": "demo-payment",
                "access_scope_key": "payment-reader",
                "file_path": bad_json,
                "allowed_root": tmp_path,
            }
        )

    bad_utf8 = tmp_path / "bad.md"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ConnectorError, match="Invalid UTF-8"):
        GitHubFixtureConnector().fetch(
            {
                "workspace_id": "demo-payment",
                "access_scope_key": "payment-reader",
                "root_dir": tmp_path,
            }
        )
    bad_utf8.unlink()

    big_file = tmp_path / "big.md"
    big_file.write_text("x" * 2048, encoding="utf-8")
    with pytest.raises(ConnectorError, match="byte limit"):
        GitHubFixtureConnector(max_bytes=512).fetch(
            {
                "workspace_id": "demo-payment",
                "access_scope_key": "payment-reader",
                "root_dir": tmp_path,
            }
        )

    outside = tmp_path.parent / f"outside_{uuid.uuid4().hex[:6]}.json"
    outside.write_text("{}", encoding="utf-8")
    try:
        with pytest.raises(ConnectorError, match="Path traversal"):
            TeamsFixtureConnector().fetch(
                {
                    "workspace_id": "demo-payment",
                    "access_scope_key": "payment-reader",
                    "file_path": outside,
                    "allowed_root": tmp_path,
                }
            )
    finally:
        outside.unlink(missing_ok=True)


@pytest.mark.unit
def test_mocked_live_connectors_pagination_and_429_retry() -> None:
    """Verify pagination, 429 retry, and live_unverified + is_synthetic=False on live adapters."""
    attempts = {"teams": 0, "jira": 0}

    def teams_handler(request: httpx.Request) -> httpx.Response:
        attempts["teams"] += 1
        if attempts["teams"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if "page=2" not in str(request.url):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "M1",
                            "createdDateTime": "2026-11-24T09:00:00Z",
                            "from": {"user": {"displayName": "Aarav"}},
                            "body": {"content": "<p>Page 1</p>"},
                        }
                    ],
                    "@odata.nextLink": "https://graph.microsoft.com/v1.0/chats/c1/messages?page=2",
                },
            )
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "id": "M2",
                        "replyToId": "M1",
                        "createdDateTime": "2026-11-24T09:05:00Z",
                        "from": {"user": {"displayName": "Priya"}},
                        "body": {"content": "<p>Page 2</p>"},
                    }
                ]
            },
        )

    teams_client = httpx.Client(transport=httpx.MockTransport(teams_handler))
    teams_live = TeamsLiveConnector(access_token="fake-token", client=teams_client)
    assert teams_live.mode == "live_unverified"
    t_res = teams_live.fetch(
        {"workspace_id": "demo-payment", "access_scope_key": "payment-reader", "chat_id": "c1"}
    )
    assert attempts["teams"] == 3
    assert t_res.records[0].is_synthetic is False
    assert "Page 1" in t_res.records[0].normalized_text
    assert "Page 2" in t_res.records[0].normalized_text

    def jira_handler(request: httpx.Request) -> httpx.Response:
        attempts["jira"] += 1
        if attempts["jira"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        if "nextPageToken=p2" not in str(request.url):
            return httpx.Response(
                200,
                json={
                    "issues": [
                        {
                            "key": "PAY-201",
                            "fields": {
                                "project": {"key": "PAY"},
                                "summary": "Live Jira 1",
                                "status": {"name": "Open"},
                            },
                        }
                    ],
                    "nextPageToken": "p2",
                },
            )
        return httpx.Response(
            200,
            json={
                "issues": [
                    {
                        "key": "PAY-202",
                        "fields": {
                            "project": {"key": "PAY"},
                            "summary": "Live Jira 2",
                            "status": {"name": "Done"},
                        },
                    }
                ]
            },
        )

    jira_client = httpx.Client(transport=httpx.MockTransport(jira_handler))
    jira_live = JiraLiveConnector(base_url="https://example.atlassian.net", client=jira_client)
    assert jira_live.mode == "live_unverified"
    j_res = jira_live.fetch(
        {"workspace_id": "demo-payment", "access_scope_key": "payment-reader"}
    )
    assert len(j_res.records) == 2
    assert all(r.is_synthetic is False for r in j_res.records)

    def gh_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("/raw.md"):
            return httpx.Response(200, text="# Live Doc\nContent")
        return httpx.Response(
            200,
            json=[
                {
                    "type": "file",
                    "name": "live.md",
                    "path": "docs/live.md",
                    "sha": "abc123",
                    "html_url": "https://github.com/org/repo/blob/main/docs/live.md",
                    "download_url": "https://raw.githubusercontent.com/org/repo/main/raw.md",
                }
            ],
        )

    gh_client = httpx.Client(transport=httpx.MockTransport(gh_handler))
    gh_live = GitHubLiveConnector(client=gh_client)
    assert gh_live.mode == "live_unverified"
    g_res = gh_live.fetch(
        {
            "workspace_id": "demo-payment",
            "access_scope_key": "payment-reader",
            "repository": "org/repo",
        }
    )
    assert len(g_res.records) == 1
    assert g_res.records[0].is_synthetic is False


@pytest.mark.integration
def test_partial_sync_failure_does_not_delete_and_non_synthetic_provenance_marked() -> None:
    """Partial/failed sync preserves existing records; non-synthetic data flips workspace flag."""
    settings = get_settings()
    app = create_app(settings)
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)

    class FailingConnector(GitHubFixtureConnector):
        def fetch(self, scope: dict, cursor: str | None = None) -> ConnectorResult:
            raise ConnectorError("Simulated network failure mid-sync")

    # Seed fixture first
    from app.connectors.ingestion import build_builtin_fixture_scope

    conn, scope = build_builtin_fixture_scope("demo-payment", "github")
    run_connector_ingestion(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        connector=conn,
        scope=scope,
    )

    with pytest.raises(ConnectorError, match="Simulated network failure"):
        run_connector_ingestion(
            SessionLocal,
            workspace_id="demo-payment",
            scope_keys=("payment-reader",),
            connector=FailingConnector(),
            scope=scope,
        )

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            active = (
                session.execute(
                    select(SourceRecord).where(
                        SourceRecord.source_type == "github",
                        SourceRecord.is_deleted.is_(False),
                    )
                )
                .scalars()
                .all()
            )
            assert len(active) >= 6
            sync = session.execute(
                select(SyncStatus).where(SyncStatus.source_type == "github")
            ).scalar_one()
            assert sync.last_error == "Simulated network failure mid-sync"

    # Non-synthetic import marks Workspace.is_synthetic = False (never eligible for Gemini)
    class NonSyntheticConnector(GitHubFixtureConnector):
        def fetch(self, scope: dict, cursor: str | None = None) -> ConnectorResult:
            return ConnectorResult(
                records=(
                    NormalizedRecordInput(
                        workspace_id="demo-payment",
                        source_type="github",
                        external_id="private-repo:secret.md",
                        project_key="PAY",
                        title="Private Doc",
                        access_scope_key="payment-reader",
                        version_hash="priv-v1",
                        raw_payload={"is_synthetic": False},
                        normalized_text="Private company text",
                        is_synthetic=False,
                    ),
                ),
                next_cursor=None,
                sync_metadata={"mode": "import"},
                authoritative_snapshot=False,
            )

    out = run_connector_ingestion(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader",),
        connector=NonSyntheticConnector(is_builtin_fixture=False),
        scope=scope,
    )
    assert out.is_synthetic is False
    with SessionLocal() as session:
        with session.begin():
            ws = session.get(Workspace, "demo-payment")
            assert ws is not None
            assert ws.is_synthetic is False
            # Restore synthetic flag for subsequent demo tests
            ws.is_synthetic = True


@pytest.mark.integration
def test_cross_workspace_isolation_same_issue_key_and_permission_revocation() -> None:
    """Identical PAY-104 key in demo-restricted never leaks; revoked scope denies ingestion."""
    settings = get_settings()
    app = create_app(settings)
    client = TestClient(app)

    sec_login = client.post("/api/v1/demo/session", json={"username": "demo-sec-lead"})
    sec_headers = {"Authorization": f"Bearer {sec_login.json()['token']}"}

    # Ingest demo-restricted (also contains PAY-104!)
    res_sec = client.post(
        "/api/v1/ingestions",
        headers=sec_headers,
        json={"workspace_id": "demo-restricted", "source_types": ["github", "teams", "jira"]},
    )
    assert res_sec.status_code == 202
    jobs_sec = {j["source_type"]: j for j in res_sec.json()["jobs"]}
    assert jobs_sec["github"]["total_records"] == 2
    assert jobs_sec["teams"]["total_records"] == 1
    assert jobs_sec["jira"]["total_records"] == 2

    # demo-analyst cannot ingest into demo-restricted
    ana_login = client.post("/api/v1/demo/session", json={"username": "demo-analyst"})
    ana_headers = {"Authorization": f"Bearer {ana_login.json()['token']}"}
    denied = client.post(
        "/api/v1/ingestions",
        headers=ana_headers,
        json={"workspace_id": "demo-restricted", "source_types": ["jira"]},
    )
    assert denied.status_code == 403

    # Permission revocation immediately blocks /api/v1/sources and /api/v1/ingestions
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)
    with SessionLocal() as session:
        with session.begin():
            scope_row = session.execute(
                select(AccessScope).where(
                    AccessScope.workspace_id == "demo-restricted",
                    AccessScope.scope_key == "security-reader",
                )
            ).scalar_one()
            scope_row.revoked_at = datetime.now(UTC)

    try:
        assert (
            client.get(
                "/api/v1/sources?workspace_id=demo-restricted", headers=sec_headers
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/ingestions",
                headers=sec_headers,
                json={"workspace_id": "demo-restricted", "source_types": ["jira"]},
            ).status_code
            == 403
        )
    finally:
        with SessionLocal() as session:
            with session.begin():
                scope_row = session.execute(
                    select(AccessScope).where(
                        AccessScope.workspace_id == "demo-restricted",
                        AccessScope.scope_key == "security-reader",
                    )
                ).scalar_one()
                scope_row.revoked_at = None
        shutil.rmtree(Path("tmp_unused"), ignore_errors=True)
