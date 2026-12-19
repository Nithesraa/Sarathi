"""Module 22 tests: GitHub commits, PRs, Actions workflows, checks, and deployments."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.auth.service import ensure_demo_seed_data
from app.chunking.service import chunk_workspace_records
from app.chunking.token_budget import DualTokenizerBudgeter, HFJsonTokenizer
from app.config import PROJECT_ROOT, get_settings
from app.connectors.base import ConnectorError
from app.connectors.github_activity import (
    GitHubActivityBundle,
    fetch_github_activity_live,
    load_github_activity_fixture,
    persist_github_activity_bundle,
    resolve_deployment_status,
)
from app.main import create_app
from app.storage.models import (
    Chunk,
    GitHubCheckRun,
    GitHubCommit,
    GitHubDeployment,
    GitHubPullRequest,
    GitHubWorkflowRun,
    SourceRecord,
)
from app.storage.rls import set_rls_context


def test_github_activity_fixture_chunking_deployment_unverified_and_rls():
    settings = get_settings()
    app = create_app(settings)
    fixture_path = PROJECT_ROOT / "fixtures" / "github" / "demo-payment" / "activity.json"
    bundle = load_github_activity_fixture(fixture_path)
    assert len(bundle.commits) == 2
    assert len(bundle.pull_requests) == 2
    assert len(bundle.workflow_runs) == 2
    assert len(bundle.check_runs) == 2
    assert len(bundle.deployments) == 3

    with TestClient(app):
        SessionLocal = app.state.session_factory
        with SessionLocal() as db:
            with db.begin():
                ensure_demo_seed_data(db)

        try:
            res = persist_github_activity_bundle(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                access_scope_key="payment-reader",
                bundle=bundle,
            )
            assert res.commits_upserted == 2
            assert res.prs_upserted == 2
            assert res.workflows_upserted == 2
            assert res.checks_upserted == 2
            assert res.deployments_upserted == 3

            budgeter = DualTokenizerBudgeter(
                HFJsonTokenizer(settings.dense_model),
                HFJsonTokenizer(settings.reranker_model),
            )
            chunk_res = chunk_workspace_records(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                budgeter=budgeter,
            )
            assert chunk_res.by_source["github"].records_processed >= 11

            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    sha1 = "c1a2b3d4e5f60001112223334445556667778881"
                    sha2 = "e5f6a7b8c9d00001112223334445556667778882"

                    stg = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="staging",
                        sha=sha1,
                    )
                    assert stg["current_status"] == "success"
                    assert len(stg["status_history"]) == 3

                    prod = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="production",
                        sha=sha1,
                    )
                    assert prod["current_status"] == "failure"
                    assert len(prod["status_history"]) == 3

                    # Empty status list -> Unverified
                    unv1 = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="production",
                        sha=sha2,
                    )
                    assert unv1["current_status"] == "Unverified"

                    # Missing deployment record -> Unverified
                    unv2 = resolve_deployment_status(
                        db,
                        workspace_id="demo-payment",
                        repository="Nithesraa/sarathi-payment-demo",
                        environment="qa",
                        sha=sha1,
                    )
                    assert unv2["current_status"] == "Unverified"

                    # Event-based chunks exist with SHA and source_url
                    dep_chunks = (
                        db.execute(
                            select(Chunk).where(
                                Chunk.workspace_id == "demo-payment",
                                Chunk.chunk_type == "github_deployment",
                                Chunk.is_parent.is_(False),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(dep_chunks) >= 3
                    assert any(c.source_locator.get("sha") == sha1 for c in dep_chunks)

            # Force-push / commit deletion reconciliation
            reduced = GitHubActivityBundle(
                repository=bundle.repository,
                branch=bundle.branch,
                is_synthetic=True,
                commits=[bundle.commits[0]],
                pull_requests=[],
                workflow_runs=[],
                check_runs=[],
                deployments=[],
            )
            rec_res = persist_github_activity_bundle(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                access_scope_key="payment-reader",
                bundle=reduced,
            )
            assert rec_res.reconciled_deleted == 1

            # RLS isolation: unset context or wrong workspace sees 0 rows
            with SessionLocal() as db:
                with db.begin():
                    assert db.execute(select(GitHubCommit)).scalars().all() == []
                    assert db.execute(select(GitHubDeployment)).scalars().all() == []
                    set_rls_context(db, "demo-restricted", ("restricted",))
                    assert db.execute(select(GitHubPullRequest)).scalars().all() == []
                    assert db.execute(select(GitHubWorkflowRun)).scalars().all() == []
                    assert db.execute(select(GitHubCheckRun)).scalars().all() == []
        finally:
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    for model in (
                        GitHubCommit,
                        GitHubPullRequest,
                        GitHubWorkflowRun,
                        GitHubCheckRun,
                        GitHubDeployment,
                    ):
                        db.execute(delete(model).where(model.workspace_id == "demo-payment"))
                    db.execute(
                        delete(SourceRecord).where(
                            SourceRecord.workspace_id == "demo-payment",
                            SourceRecord.external_id.like("gh-%"),
                        )
                    )


def test_github_activity_mock_live_api_and_allowlists():
    sha = "abc1234567890000"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": sha,
                        "html_url": f"https://github.com/org/repo/commit/{sha}",
                        "commit": {
                            "message": "PAY-104: add webhook backoff",
                            "author": {"name": "Aarav", "date": "2026-12-01T10:00:00Z"},
                        },
                    }
                ],
            )
        if path.endswith(f"/commits/{sha}"):
            return httpx.Response(200, json={"files": [{"filename": "src/webhook.py"}]})
        if path.endswith("/check-runs"):
            return httpx.Response(
                200,
                json={
                    "check_runs": [
                        {
                            "id": 11,
                            "name": "ci-lint",
                            "status": "completed",
                            "conclusion": "success",
                            "html_url": "https://github.com/org/repo/runs/11",
                            "completed_at": "2026-12-01T10:02:00Z",
                        }
                    ]
                },
            )
        if path.endswith(f"/commits/{sha}/status"):
            return httpx.Response(
                200,
                json={
                    "state": "success",
                    "statuses": [
                        {
                            "id": 778,
                            "context": "ci/webhook-status",
                            "state": "success",
                            "target_url": "https://github.com/org/repo/runs/778",
                            "updated_at": "2026-12-01T10:02:30Z",
                        }
                    ],
                },
            )
        if path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    {
                        "number": 7,
                        "title": "PAY-104: webhook backoff",
                        "state": "closed",
                        "merged_at": "2026-12-01T10:05:00Z",
                        "head": {"sha": sha},
                        "merge_commit_sha": sha,
                        "base": {"ref": "main"},
                        "user": {"login": "aarav"},
                        "html_url": "https://github.com/org/repo/pull/7",
                        "updated_at": "2026-12-01T10:05:00Z",
                    }
                ],
            )
        if path.endswith("/pulls/7/files"):
            return httpx.Response(200, json=[{"filename": "src/webhook.py"}])
        if path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 99,
                            "name": "CI",
                            "head_branch": "main",
                            "head_sha": sha,
                            "status": "completed",
                            "conclusion": "success",
                            "html_url": "https://github.com/org/repo/actions/runs/99",
                            "updated_at": "2026-12-01T10:03:00Z",
                        }
                    ]
                },
            )
        if path.endswith("/deployments"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 501,
                        "environment": "staging",
                        "sha": sha,
                        "creator": {"login": "bot"},
                        "url": "https://api.github.com/repos/org/repo/deployments/501",
                        "updated_at": "2026-12-01T10:10:00Z",
                    },
                    {
                        "id": 502,
                        "environment": "unapproved-env",
                        "sha": sha,
                        "creator": {"login": "bot"},
                        "updated_at": "2026-12-01T10:10:00Z",
                    },
                ],
            )
        if path.endswith("/deployments/501/statuses"):
            return httpx.Response(
                200,
                json=[
                    {
                        "state": "success",
                        "description": "Deployed to staging",
                        "created_at": "2026-12-01T10:10:00Z",
                    }
                ],
            )
        return httpx.Response(404, json={"message": "not found"})

    bundle = fetch_github_activity_live(
        repository="org/repo",
        branch="main",
        token="test-token",
        allowed_repositories=("org/repo",),
        allowed_branches=("main",),
        allowed_environments=("staging", "production"),
        transport=httpx.MockTransport(handler),
        is_synthetic=True,
    )
    assert len(bundle.commits) == 1
    assert bundle.commits[0]["changed_files"] == ["src/webhook.py"]
    assert bundle.pull_requests[0]["merged"] is True
    assert bundle.workflow_runs[0]["conclusion"] == "success"
    assert bundle.check_runs[0]["name"] == "ci-lint"
    assert any(
        c["name"] == "ci/webhook-status" and c["conclusion"] == "success"
        for c in bundle.check_runs
    )
    assert len(bundle.deployments) == 1
    assert bundle.deployments[0]["environment"] == "staging"

    with pytest.raises(ConnectorError):
        fetch_github_activity_live(
            repository="org/other",
            branch="main",
            token="test-token",
            allowed_repositories=("org/repo",),
            transport=httpx.MockTransport(handler),
        )
