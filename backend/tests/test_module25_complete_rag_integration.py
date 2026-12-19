"""Module 25 E2E tests: GitHub activity, Jira comments/attachments, linking, episodes, & ACL."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.auth.service import ensure_demo_seed_data
from app.auth.teams_service import is_approved_synthetic_question
from app.chunking.service import chunk_workspace_records
from app.chunking.token_budget import DualTokenizerBudgeter, HFJsonTokenizer
from app.config import PROJECT_ROOT, get_settings
from app.connectors.github_activity import (
    load_github_activity_fixture,
    persist_github_activity_bundle,
)
from app.connectors.jira_attachments import (
    DownloadedAttachment,
    persist_jira_comments_and_attachments,
)
from app.delivery.episodes import build_workspace_episodes, list_authorized_episodes
from app.embeddings.indexing import index_workspace_chunks
from app.embeddings.provider import BgeSmallOnnxProvider
from app.extraction import create_attachment_extraction_handler
from app.generation.orchestrator import execute_rag_query
from app.generation.providers import GenerationOutput, LLMProvider
from app.jobs.queue import run_worker_once
from app.main import create_app
from app.retrieval.pipeline import run_authorized_retrieval
from app.retrieval.reranker import MiniLmOnnxReranker
from app.storage.models import (
    Chunk,
    DeliveryEpisode,
    Entity,
    EntityLink,
    EpisodeEvidence,
    GitHubCheckRun,
    GitHubCommit,
    GitHubDeployment,
    GitHubPullRequest,
    GitHubWorkflowRun,
    IndexJob,
    JiraAttachment,
    JiraComment,
    JiraIssueState,
    Principal,
    SourceRecord,
    SourceRevision,
)
from app.storage.rls import set_rls_context

FIXTURE_ATT_DIR = PROJECT_ROOT / "fixtures" / "jira" / "demo-payment" / "attachments"


class _MockDeterministicLLM(LLMProvider):
    provider_name = "mock"
    model_name = "mock-deterministic"

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float = 30.0,
    ) -> GenerationOutput:
        return GenerationOutput(
            raw_text=json.dumps(
                {
                    "status": "answered",
                    "claims": [
                        {
                            "kind": "fact",
                            "text": "Evidence-grounded response based on authorized records.",
                            "evidence_ids": ["E1"],
                        }
                    ],
                    "limitations": [],
                    "proposed_actions": [],
                }
            ),
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=1.0,
        )


def test_module25_end_to_end_rag_linking_episodes_and_security(tmp_path: Path):
    settings = get_settings()
    app = create_app(settings)

    png_path = FIXTURE_ATT_DIR / "checkout-timeout-error.png"
    pdf_path = FIXTURE_ATT_DIR / "merchant-requirements.pdf"
    docx_path = FIXTURE_ATT_DIR / "client-feedback.docx"

    def _dl(p: Path) -> DownloadedAttachment:
        b = p.read_bytes()
        return DownloadedAttachment(
            sha256=hashlib.sha256(b).hexdigest(),
            size_bytes=len(b),
            storage_path=str(p),
        )

    with TestClient(app):
        SessionLocal = app.state.session_factory
        with SessionLocal() as db:
            with db.begin():
                ensure_demo_seed_data(db)
                principal_id = (
                    db.execute(select(Principal.id).where(Principal.username == "demo-analyst"))
                    .scalar_one()
                )

        try:
            # 1. Persist synthetic GitHub activity
            gh_bundle = load_github_activity_fixture(
                PROJECT_ROOT / "fixtures" / "github" / "demo-payment" / "activity.json"
            )
            persist_github_activity_bundle(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                access_scope_key="payment-reader",
                bundle=gh_bundle,
            )

            # 2. Persist synthetic Jira issue PAY-104 (Done) + client comment + 3 attachments
            # plus a restricted comment/attachment in same workspace under "payment-internal"
            issue_rec_id = uuid.uuid5(uuid.NAMESPACE_DNS, "mod25-pay104")
            created_issue_state = False
            prev_status: str | None = None
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    existing_js = db.execute(
                        select(JiraIssueState).where(
                            JiraIssueState.workspace_id == "demo-payment",
                            JiraIssueState.issue_key == "PAY-104",
                        )
                    ).scalar_one_or_none()
                    if existing_js is not None:
                        prev_status = existing_js.status
                        existing_js.status = "Done"
                    else:
                        created_issue_state = True
                        sr = SourceRecord(
                            id=issue_rec_id,
                            workspace_id="demo-payment",
                            source_type="jira",
                            external_id="mod25:PAY-104",
                            project_key="PAY",
                            title="PAY-104: Payment Gateway v2 Checkout",
                            access_scope_key="payment-reader",
                            is_deleted=False,
                        )
                        db.add(sr)
                        db.flush()
                        rev = SourceRevision(
                            id=uuid.uuid4(),
                            workspace_id="demo-payment",
                            record_id=sr.id,
                            revision_number=1,
                            version_hash="mod25pay104v1",
                            content_hash="mod25pay104v1",
                            raw_payload={
                                "issue_key": "PAY-104",
                                "summary": "Gateway v2 Checkout",
                            },
                            normalized_text="PAY-104 Gateway v2 Checkout",
                            event_time=datetime.now(UTC),
                            ingested_at=datetime.now(UTC),
                        )
                        db.add(rev)
                        db.flush()
                        sr.current_revision_id = rev.id
                        db.add(
                            JiraIssueState(
                                id=uuid.uuid4(),
                                workspace_id="demo-payment",
                                record_id=sr.id,
                                issue_key="PAY-104",
                                project_key="PAY",
                                summary="Gateway v2 Checkout",
                                status="Done",
                                priority="High",
                                assignee="Aarav Mehta",
                            )
                        )

            issues_payload = [
                {
                    "issue_key": "PAY-104",
                    "project_key": "PAY",
                    "access_scope_key": "payment-reader",
                    "comments": [
                        {
                            "comment_id": "25001",
                            "author_name": "Priya Nair (Client)",
                            "author_account_id": "client-acc-1",
                            "jsd_public": True,
                            "created_at": "2026-12-18T09:00:00Z",
                            "updated_at": "2026-12-18T09:00:00Z",
                            "body_text": (
                                "Client feedback: checkout returns 504 timeout on staging "
                                "and sandbox credentials are still missing."
                            ),
                            "verified_attachment_ids": ["att-2501"],
                            "source_url": "https://nithesraa006-1796886487744.atlassian.net/browse/PAY-104?focusedCommentId=25001",
                        }
                    ],
                    "attachments": [
                        {
                            "attachment_id": "att-2501",
                            "filename": "checkout-timeout-error.png",
                            "mime_type": "image/png",
                            "size_bytes": png_path.stat().st_size,
                            "content_url": "https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/2501",
                            "created_at": "2026-12-18T09:00:00Z",
                        },
                        {
                            "attachment_id": "att-2502",
                            "filename": "merchant-requirements.pdf",
                            "mime_type": "application/pdf",
                            "size_bytes": pdf_path.stat().st_size,
                            "content_url": "https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/2502",
                            "created_at": "2026-12-18T09:05:00Z",
                        },
                        {
                            "attachment_id": "att-2503",
                            "filename": "client-feedback.docx",
                            "mime_type": (
                                "application/vnd.openxmlformats-officedocument."
                                "wordprocessingml.document"
                            ),
                            "size_bytes": docx_path.stat().st_size,
                            "content_url": "https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/2503",
                            "created_at": "2026-12-18T09:10:00Z",
                        },
                    ],
                },
                {
                    "issue_key": "PAY-998",
                    "project_key": "PAY",
                    "access_scope_key": "payment-internal",
                    "comments": [
                        {
                            "comment_id": "25998",
                            "author_name": "SecOps",
                            "author_account_id": "sec-1",
                            "jsd_public": False,
                            "created_at": "2026-12-18T09:20:00Z",
                            "updated_at": "2026-12-18T09:20:00Z",
                            "body_text": "SECRET_INTERNAL_TOKEN_998 should never leak.",
                            "verified_attachment_ids": [],
                        }
                    ],
                    "attachments": [],
                },
            ]
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    db.execute(
                        delete(IndexJob).where(
                            IndexJob.workspace_id == "demo-payment",
                            IndexJob.job_type == "extract_attachment",
                        )
                    )
            persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                issues_payload=issues_payload,
                client_account_ids={"client-acc-1"},
                downloaded_by_att_id={
                    "att-2501": _dl(png_path),
                    "att-2502": _dl(pdf_path),
                    "att-2503": _dl(docx_path),
                },
            )

            budgeter = DualTokenizerBudgeter(
                HFJsonTokenizer(settings.dense_model),
                HFJsonTokenizer(settings.reranker_model),
            )
            embedder = BgeSmallOnnxProvider()
            reranker = MiniLmOnnxReranker()

            handler = create_attachment_extraction_handler(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                is_synthetic=True,
                auto_index=True,
                budgeter=budgeter,
                embedder=embedder,
            )
            for _ in range(3):
                assert run_worker_once(
                    SessionLocal,
                    worker_id="mod25-worker",
                    workspace_id="demo-payment",
                    scope_keys=("payment-reader", "default"),
                    handler=handler,
                    settings=settings,
                )

            # Chunk + index all remaining GitHub activity & Jira comments
            chunk_workspace_records(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                budgeter=budgeter,
            )
            index_workspace_chunks(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                provider=embedder,
            )

            # 3. Build cross-source episodes and verify Jira Done vs Production failure conflict
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    build_workspace_episodes(
                        db,
                        workspace_id="demo-payment",
                        scope_keys=("payment-reader", "default"),
                    )
                    eps = list_authorized_episodes(
                        db,
                        workspace_id="demo-payment",
                        scope_keys=("payment-reader", "default"),
                        issue_key="PAY-104",
                    )
                    assert len(eps) == 1
                    ep_sum = eps[0].summary
                    assert len(ep_sum["commits"]) >= 1
                    assert len(ep_sum["deployments"]) >= 1
                    assert any(
                        d["environment"] == "production" and d["current_status"] == "failure"
                        for d in ep_sum["deployments"]
                    )
                    assert ep_sum["recorded_state"]["production_deployment"] != "success"
                    assert ep_sum["recorded_state"]["staging_deployment"] == "success"
                    assert len(ep_sum["client_feedback"]) >= 1
                    assert len(ep_sum["attachments"]) >= 3
                    assert any("Done" in c for c in ep_sum["conflicts"])

            # 4. Run all 10 required E2E queries through retrieval + mocked LLM
            questions_and_checks = [
                ("What changes were committed for PAY-104?", "commit"),
                ("Has PAY-104 been deployed to production?", "production"),
                ("Why did the latest deployment fail?", "failure"),
                ("What feedback did the client provide for PAY-104?", "staging"),
                ("What error is shown in the attached screenshot?", "504"),
                ("What requirements are mentioned in the attached PDF?", "HMAC-SHA256"),
                ("What acceptance criteria are mentioned in the DOCX?", "Sandbox Auth"),
                (
                    "Jira says Done, but has the implementation actually been "
                    "successfully deployed?",
                    "production",
                ),
                ("Has the client-reported issue been resolved?", "504"),
                ("What evidence is missing before release approval?", "QA"),
            ]
            mock_llm = _MockDeterministicLLM()
            for q, expected_kw in questions_and_checks:
                assert is_approved_synthetic_question(q)
                with SessionLocal() as db:
                    with db.begin():
                        set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                        ret = run_authorized_retrieval(
                            db,
                            question=q,
                            workspace_id="demo-payment",
                            scope_keys=("payment-reader", "default"),
                            embedding_provider=embedder,
                            reranker=reranker,
                        )
                        combined = " ".join(ev.raw_text for ev in ret.selected_evidence)
                        if ret.deployment_lookups:
                            combined += " " + " ".join(
                                f"{d.environment} {d.current_status}"
                                for d in ret.deployment_lookups
                            )
                        assert expected_kw.lower() in combined.lower(), f"Failed query: {q}"
                        assert "SECRET_INTERNAL_TOKEN_998" not in combined

                res_out, _ = execute_rag_query(
                    SessionLocal,
                    settings=settings,
                    principal_id=principal_id,
                    workspace_id="demo-payment",
                    scope_keys=("payment-reader", "default"),
                    question=q,
                    embedding_provider=embedder,
                    reranker=reranker,
                    llm_provider=mock_llm,
                )
                assert res_out.status in {"answered", "exact_lookup"}

            # 5. Same-workspace restricted-scope RLS audit on GitHub activity tables
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("default",))
                    assert db.execute(select(GitHubCommit)).scalars().all() == []
                    assert db.execute(select(GitHubDeployment)).scalars().all() == []
                    assert db.execute(select(JiraComment)).scalars().all() == []
                    assert db.execute(select(JiraAttachment)).scalars().all() == []

            # 6. Deletion invalidation removes attachment chunks from search
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    db.execute(
                        delete(IndexJob).where(
                            IndexJob.workspace_id == "demo-payment",
                            IndexJob.job_type == "extract_attachment",
                        )
                    )
            persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                issues_payload=[
                    {
                        **issues_payload[0],
                        "attachments": issues_payload[0]["attachments"][:2],
                    }
                ],
                client_account_ids={"client-acc-1"},
                downloaded_by_att_id={
                    "att-2501": _dl(png_path),
                    "att-2502": _dl(pdf_path),
                },
            )
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    att3 = db.execute(
                        select(JiraAttachment).where(JiraAttachment.attachment_id == "att-2503")
                    ).scalar_one()
                    assert att3.is_deleted is True
                    ext_sr3 = db.get(SourceRecord, att3.extracted_record_id)
                    assert ext_sr3 is not None and ext_sr3.is_deleted is True
                    ret_after = run_authorized_retrieval(
                        db,
                        question="What acceptance criteria are mentioned in the DOCX?",
                        workspace_id="demo-payment",
                        scope_keys=("payment-reader", "default"),
                        embedding_provider=embedder,
                        reranker=reranker,
                    )
                    assert all(
                        ev.source_locator.get("attachment_id") != "att-2503"
                        for ev in ret_after.selected_evidence
                    )
        finally:
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(
                        db, "demo-payment", ("payment-reader", "payment-internal", "default")
                    )
                    for model_cls in (
                        EpisodeEvidence,
                        DeliveryEpisode,
                        EntityLink,
                        Entity,
                        IndexJob,
                        JiraAttachment,
                        JiraComment,
                        GitHubDeployment,
                        GitHubCheckRun,
                        GitHubWorkflowRun,
                        GitHubPullRequest,
                        GitHubCommit,
                    ):
                        db.execute(
                            delete(model_cls).where(model_cls.workspace_id == "demo-payment")
                        )
                    if created_issue_state:
                        db.execute(
                            delete(JiraIssueState).where(JiraIssueState.record_id == issue_rec_id)
                        )
                    elif prev_status is not None:
                        existing_js = db.execute(
                            select(JiraIssueState).where(
                                JiraIssueState.workspace_id == "demo-payment",
                                JiraIssueState.issue_key == "PAY-104",
                            )
                        ).scalar_one_or_none()
                        if existing_js is not None:
                            existing_js.status = prev_status
                    sr_ids = (
                        db.execute(
                            select(SourceRecord.id).where(
                                SourceRecord.workspace_id == "demo-payment",
                                SourceRecord.external_id.like("jira-%")
                                | SourceRecord.external_id.like("github-%")
                                | (SourceRecord.id == issue_rec_id),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if sr_ids:
                        db.execute(delete(Chunk).where(Chunk.record_id.in_(sr_ids)))
                        for sr in db.execute(
                            select(SourceRecord).where(SourceRecord.id.in_(sr_ids))
                        ).scalars():
                            sr.current_revision_id = None
                        db.flush()
                        db.execute(delete(SourceRevision).where(SourceRevision.record_id.in_(sr_ids)))
                        db.execute(delete(SourceRecord).where(SourceRecord.id.in_(sr_ids)))


def test_primary_ingestion_preserves_secondary_activity_and_attachment_records() -> None:
    """Primary github/jira sync must not tombstone activity, comment, or attachment rows."""
    from app.connectors.ingestion import (
        _is_secondary_pipeline_record,
        build_builtin_fixture_scope,
        run_connector_ingestion,
    )
    from app.storage.repository import upsert_source_record_revision

    for ext_id in (
        "gh-commit:Nithesraa/sarathi-payment-demo:413edd76",
        "gh-pr:Nithesraa/sarathi-payment-demo:1",
        "gh-deploy:Nithesraa/sarathi-payment-demo:1",
        "jira-comment:PAY-104:10033",
        "jira-attachment:PAY-104:10034",
        "jira-attachment-text:PAY-104:10034",
    ):
        assert _is_secondary_pipeline_record(ext_id) is True
    assert _is_secondary_pipeline_record("Nithesraa/sarathi-payment-demo:docs/release.md") is False

    settings = get_settings()
    app = create_app(settings)
    with TestClient(app):
        sf = app.state.session_factory
        scope_keys = ("payment-reader",)
        created_ids: list[uuid.UUID] = []
        with sf() as db:
            with db.begin():
                ensure_demo_seed_data(db)
                set_rls_context(db, "demo-payment", scope_keys)
                for st, ext_id in (
                    ("github", "gh-commit:test-preserve:abc123"),
                    ("jira", "jira-comment:PAY-104:test-preserve"),
                ):
                    rec, _, _ = upsert_source_record_revision(
                        db,
                        workspace_id="demo-payment",
                        source_type=st,
                        external_id=ext_id,
                        project_key="PAY",
                        title=ext_id,
                        access_scope_key="payment-reader",
                        version_hash="v1",
                        raw_payload={"is_synthetic": True},
                        normalized_text="synthetic preserve check",
                    )
                    created_ids.append(rec.id)

        try:
            for src in ("github", "jira"):
                conn, scope = build_builtin_fixture_scope("demo-payment", src)
                run_connector_ingestion(
                    sf,
                    workspace_id="demo-payment",
                    scope_keys=scope_keys,
                    connector=conn,
                    scope=scope,
                )
            with sf() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", scope_keys)
                    rows = db.execute(
                        select(SourceRecord).where(SourceRecord.id.in_(created_ids))
                    ).scalars().all()
                    assert len(rows) == 2
                    assert all(r.is_deleted is False for r in rows)
        finally:
            with sf() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", scope_keys)
                    for sr in db.execute(
                        select(SourceRecord).where(SourceRecord.id.in_(created_ids))
                    ).scalars():
                        sr.current_revision_id = None
                    db.flush()
                    db.execute(delete(SourceRevision).where(SourceRevision.record_id.in_(created_ids)))
                    db.execute(delete(SourceRecord).where(SourceRecord.id.in_(created_ids)))
