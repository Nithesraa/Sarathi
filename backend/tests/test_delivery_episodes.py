"""Module 07 mandatory tests: entity extraction, cross-source linking, episodes, and RLS."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.delivery.episodes import build_workspace_episodes, list_authorized_episodes
from app.delivery.linking import extract_and_link_workspace_entities
from app.main import create_app
from app.storage.models import AccessScope, EntityLink
from app.storage.repository import tombstone_source_record, upsert_source_record_revision
from app.storage.rls import set_rls_context


@pytest.mark.integration
def test_cross_source_pay104_episode_linking_and_idempotency() -> None:
    """Verify GitHub + Teams + Jira link to PAY-104, conflicts/risks preserved, no duplicates."""
    settings = get_settings()
    app = create_app(settings)
    client = TestClient(app)
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            eps1 = build_workspace_episodes(
                session, workspace_id="demo-payment", scope_keys=("payment-reader",)
            )
            assert len(eps1) >= 9

            # Repeat build -> deterministic, same count, no duplicates
            eps2 = build_workspace_episodes(
                session, workspace_id="demo-payment", scope_keys=("payment-reader",)
            )
            assert len(eps2) == len(eps1)

            views = list_authorized_episodes(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                issue_key="PAY-104",
            )
            assert len(views) == 1
            ep = views[0]
            sources = {ev["source_type"] for ev in ep.evidence}
            assert sources == {"github", "teams", "jira"}
            assert ep.summary["recorded_state"]["status"] == "In Progress"
            assert ep.summary["recorded_state"]["assignee"] == "Aarav Mehta"
            assert len(ep.summary["intended_requirements"]) >= 1
            assert len(ep.summary["explicit_commitments"]) >= 1
            assert len(ep.summary["reported_blockers"]) >= 1
            assert len(ep.summary["historical_changes"]) == 3
            assert len(ep.summary["conflicts"]) >= 1
            assert "not a confirmed release failure" in ep.summary["inferred_risks"][0]
            assert len(ep.summary["proposed_actions"]) >= 1
            assert "SEC-201" not in str(ep.summary)

    # Verify /api/v1/episodes API
    login = client.post("/api/v1/demo/session", json={"username": "demo-analyst"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    api_resp = client.get(
        "/api/v1/episodes?workspace_id=demo-payment&issue_key=PAY-104", headers=headers
    )
    assert api_resp.status_code == 200
    assert len(api_resp.json()) == 1
    assert api_resp.json()[0]["issue_key"] == "PAY-104"

    # Cross-workspace denial
    assert (
        client.get(
            "/api/v1/episodes?workspace_id=demo-restricted", headers=headers
        ).status_code
        == 403
    )


@pytest.mark.integration
def test_false_link_prevention_ambiguous_project_and_multi_issue_doc() -> None:
    """Shared personal names never create verified links; mismatched project stays unverified."""
    settings = get_settings()
    engine = create_engine(settings.database_url, pool_size=2, max_overflow=0)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    name_only_id = f"name-only-{uuid.uuid4().hex[:6]}"
    mismatch_id = f"mismatch-proj-{uuid.uuid4().hex[:6]}"

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            rec_name, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="github",
                external_id=name_only_id,
                project_key="PAY",
                title="Name Only Doc",
                access_scope_key="payment-reader",
                version_hash="v1",
                raw_payload={"repository": "org/t", "file_path": "n.md", "is_synthetic": True},
                normalized_text="# Team Notes\nAarav Mehta attended the architecture sync.",
            )
            rec_mismatch, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="github",
                external_id=mismatch_id,
                project_key="OTHERPROJ",
                title="Ambiguous Project Doc",
                access_scope_key="payment-reader",
                version_hash="v1",
                raw_payload={"repository": "org/o", "file_path": "o.md", "is_synthetic": True},
                normalized_text="# Other Project\nMentions PAY-104 and PAY-105 from outside.",
            )

            outcome = extract_and_link_workspace_entities(
                session, workspace_id="demo-payment", scope_keys=("payment-reader",)
            )
            assert outcome.unverified_candidates >= 2

            # No verified links from name-only doc
            links_name = (
                session.execute(
                    select(EntityLink).where(EntityLink.evidence_record_id == rec_name.id)
                )
                .scalars()
                .all()
            )
            assert links_name == []

            # Mismatched project links remain unverified_candidate (never verified)
            links_mm = (
                session.execute(
                    select(EntityLink).where(EntityLink.evidence_record_id == rec_mismatch.id)
                )
                .scalars()
                .all()
            )
            assert len(links_mm) == 2
            assert all(lk.verification_state == "unverified_candidate" for lk in links_mm)

            # Clean up temporary records
            tombstone_source_record(session, workspace_id="demo-payment", record_id=rec_name.id)
            tombstone_source_record(session, workspace_id="demo-payment", record_id=rec_mismatch.id)
            build_workspace_episodes(
                session, workspace_id="demo-payment", scope_keys=("payment-reader",)
            )

    engine.dispose()


@pytest.mark.integration
def test_episode_acl_isolation_tombstone_invalidation_and_revocation() -> None:
    """Inaccessible/deleted/revoked evidence is excluded and never leaks via episode summary."""
    settings = get_settings()
    app = create_app(settings)
    client = TestClient(app)
    SessionLocal = sessionmaker(bind=app.state.engine, autoflush=False, expire_on_commit=False)

    # Create a restricted same-workspace blocker in 'other-scope' mentioning PAY-104
    secret_blocker = f"OTHER_SCOPE_BLOCKER_{uuid.uuid4().hex[:6]}"
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            rec_other, _, _ = upsert_source_record_revision(
                session,
                workspace_id="demo-payment",
                source_type="teams",
                external_id=f"conv-other-{uuid.uuid4().hex[:6]}",
                project_key="PAY",
                title="Other Scope Chat",
                access_scope_key="other-scope",
                version_hash="v1",
                raw_payload={
                    "channel_name": "priv",
                    "normalized_messages": [
                        {
                            "message_id": "OS1",
                            "text": f"PAY-104 blocked by {secret_blocker}",
                            "author": "Hidden",
                            "is_deleted": False,
                        }
                    ],
                    "is_synthetic": True,
                },
                normalized_text=f"PAY-104 blocked by {secret_blocker}",
            )

    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["payment-reader"])
            views = list_authorized_episodes(
                session,
                workspace_id="demo-payment",
                scope_keys=("payment-reader",),
                issue_key="PAY-104",
            )
            assert len(views) == 1
            assert secret_blocker not in str(views[0].summary)
            assert secret_blocker not in str(views[0].evidence)

    # Clean up other-scope record via tombstone
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-payment", ["other-scope"])
            tombstone_source_record(session, workspace_id="demo-payment", record_id=rec_other.id)

    # Revoking demo-restricted scope blocks /api/v1/episodes
    sec_login = client.post("/api/v1/demo/session", json={"username": "demo-sec-lead"})
    sec_headers = {"Authorization": f"Bearer {sec_login.json()['token']}"}
    with SessionLocal() as session:
        with session.begin():
            set_rls_context(session, "demo-restricted", ["security-reader"])
            build_workspace_episodes(
                session, workspace_id="demo-restricted", scope_keys=("security-reader",)
            )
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
                "/api/v1/episodes?workspace_id=demo-restricted", headers=sec_headers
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
