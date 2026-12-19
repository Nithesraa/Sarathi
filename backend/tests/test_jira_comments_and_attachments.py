"""Module 23 tests: Jira paginated comments, client classification, and secure attachments."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.auth.service import ensure_demo_seed_data
from app.config import PROJECT_ROOT, get_settings
from app.connectors.base import ConnectorError
from app.connectors.jira_attachments import (
    adf_extract_media_refs,
    classify_comment_author_role,
    download_jira_attachment,
    fetch_paginated_jira_comments,
    persist_jira_comments_and_attachments,
)
from app.main import create_app
from app.storage.models import (
    IndexJob,
    JiraAttachment,
    JiraComment,
    SourceRecord,
    SourceRevision,
)
from app.storage.rls import set_rls_context


def test_jira_comment_pagination_classification_and_media_refs():
    assert (
        classify_comment_author_role(
            author_account_id="client-acc-1",
            jsd_public=True,
            client_account_ids={"client-acc-1"},
        )
        == "client"
    )
    assert (
        classify_comment_author_role(
            author_account_id="eng-acc-2",
            jsd_public=False,
            client_account_ids={"client-acc-1"},
        )
        == "commenter"
    )
    # Unmapped external user must not be assumed to be client even if jsd_public is True/None
    assert (
        classify_comment_author_role(
            author_account_id="ext-acc-9",
            jsd_public=True,
            client_account_ids={"client-acc-1"},
        )
        == "commenter"
    )

    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        start_at = int(request.url.params.get("startAt", "0"))
        calls.append(start_at)
        if start_at == 0:
            return httpx.Response(
                200,
                json={
                    "startAt": 0,
                    "maxResults": 1,
                    "total": 2,
                    "isLast": False,
                    "comments": [{"id": "c1", "body": {"type": "doc", "content": []}}],
                },
            )
        return httpx.Response(
            200,
            json={
                "startAt": 1,
                "maxResults": 1,
                "total": 2,
                "isLast": True,
                "comments": [{"id": "c2", "body": {"type": "doc", "content": []}}],
            },
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        rows = fetch_paginated_jira_comments(
            client,
            base_url="https://example.atlassian.net",
            issue_key="PAY-104",
            headers={"Authorization": "Basic test"},
        )
    assert calls == [0, 1]
    assert [r["id"] for r in rows] == ["c1", "c2"]

    refs = adf_extract_media_refs(
        {
            "type": "doc",
            "content": [
                {
                    "type": "mediaSingle",
                    "content": [
                        {
                            "type": "media",
                            "attrs": {
                                "id": "adf-media-uuid-999",
                                "type": "file",
                                "collection": "jira-104",
                                "alt": "shot.png",
                            },
                        }
                    ],
                }
            ],
        }
    )
    assert refs == [
        {
            "media_id": "adf-media-uuid-999",
            "media_type": "file",
            "collection": "jira-104",
            "alt": "shot.png",
        }
    ]


def test_secure_attachment_download_controls(tmp_path: Path):
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"synthetic-png-data"
    pdf_bytes = b"%PDF-1.4\n%synthetic-pdf"
    seen_redirect_auth: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/redirect-cdn"):
            return httpx.Response(
                302,
                headers={"Location": "https://cdn.example.net/files/checkout.png"},
            )
        if request.url.host == "cdn.example.net":
            seen_redirect_auth.append(request.headers.get("Authorization"))
            return httpx.Response(200, content=png_bytes)
        if request.url.path.endswith("/redirect-evil"):
            return httpx.Response(
                302,
                headers={"Location": "https://evil.example.org/payload.png"},
            )
        if request.url.path.endswith("/oversized.pdf"):
            return httpx.Response(200, content=b"%PDF-" + (b"x" * 1024))
        if request.url.path.endswith("/spoofed.png"):
            return httpx.Response(200, content=b"NOT_A_PNG_EXE")
        if request.url.path.endswith("/valid.pdf"):
            return httpx.Response(200, content=pdf_bytes)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    allowed = ("https://example.atlassian.net", "https://cdn.example.net")

    # 1. Allowlisted cross-host redirect strips Authorization header and verifies PNG magic bytes
    dl = download_jira_attachment(
        content_url="https://example.atlassian.net/redirect-cdn",
        filename="../checkout-timeout-error.png",
        mime_type="image/png",
        workspace_id="demo-payment",
        allowed_origins=allowed,
        auth_headers={"Authorization": "Basic secret-token"},
        cache_root=tmp_path,
        transport=transport,
    )
    assert seen_redirect_auth == [None]
    assert dl.sha256 == hashlib.sha256(png_bytes).hexdigest()
    assert dl.size_bytes == len(png_bytes)
    assert Path(dl.storage_path).exists()
    assert Path(dl.storage_path).parent == tmp_path / "demo-payment"

    # 2. Valid PDF download
    dl_pdf = download_jira_attachment(
        content_url="https://example.atlassian.net/valid.pdf",
        filename="merchant-requirements.pdf",
        mime_type="application/pdf",
        workspace_id="demo-payment",
        allowed_origins=allowed,
        auth_headers={"Authorization": "Basic secret-token"},
        cache_root=tmp_path,
        transport=transport,
    )
    assert dl_pdf.sha256 == hashlib.sha256(pdf_bytes).hexdigest()

    # 3. Untrusted initial origin rejected
    with pytest.raises(ConnectorError, match="not allowlisted"):
        download_jira_attachment(
            content_url="https://evil.example.org/file.png",
            filename="file.png",
            mime_type="image/png",
            workspace_id="demo-payment",
            allowed_origins=allowed,
            auth_headers={},
            cache_root=tmp_path,
            transport=transport,
        )

    # 4. Redirect to untrusted host blocked
    with pytest.raises(ConnectorError, match="untrusted attachment host"):
        download_jira_attachment(
            content_url="https://example.atlassian.net/redirect-evil",
            filename="file.png",
            mime_type="image/png",
            workspace_id="demo-payment",
            allowed_origins=allowed,
            auth_headers={},
            cache_root=tmp_path,
            transport=transport,
        )

    # 5. Oversized payload rejected
    with pytest.raises(ConnectorError, match="exceeds"):
        download_jira_attachment(
            content_url="https://example.atlassian.net/oversized.pdf",
            filename="oversized.pdf",
            mime_type="application/pdf",
            workspace_id="demo-payment",
            allowed_origins=allowed,
            auth_headers={},
            max_bytes=512,
            cache_root=tmp_path,
            transport=transport,
        )

    # 6. MIME / magic-byte mismatch rejected
    with pytest.raises(ConnectorError, match="magic|signature|declared MIME"):
        download_jira_attachment(
            content_url="https://example.atlassian.net/spoofed.png",
            filename="spoofed.png",
            mime_type="image/png",
            workspace_id="demo-payment",
            allowed_origins=allowed,
            auth_headers={},
            cache_root=tmp_path,
            transport=transport,
        )


def test_persist_jira_comments_attachments_reconciliation_jobs_and_rls(tmp_path: Path):
    settings = get_settings()
    app = create_app(settings)
    fixture_path = (
        PROJECT_ROOT / "fixtures" / "jira" / "demo-payment" / "comments_and_attachments.json"
    )
    data = json.loads(fixture_path.read_text(encoding="utf-8"))

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"checkout-timeout-screenshot"
    pdf_bytes = b"%PDF-1.4\n%merchant-reqs"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/2001"):
            return httpx.Response(200, content=png_bytes)
        if request.url.path.endswith("/2002"):
            return httpx.Response(200, content=pdf_bytes)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    allowed = ("https://nithesraa006-1796886487744.atlassian.net",)
    dl_png = download_jira_attachment(
        content_url=data["issues"][0]["attachments"][0]["content_url"],
        filename="checkout-timeout-error.png",
        mime_type="image/png",
        workspace_id="demo-payment",
        allowed_origins=allowed,
        auth_headers={"Authorization": "Basic test"},
        cache_root=tmp_path,
        transport=transport,
    )
    dl_pdf = download_jira_attachment(
        content_url=data["issues"][0]["attachments"][1]["content_url"],
        filename="merchant-requirements.pdf",
        mime_type="application/pdf",
        workspace_id="demo-payment",
        allowed_origins=allowed,
        auth_headers={"Authorization": "Basic test"},
        cache_root=tmp_path,
        transport=transport,
    )

    with TestClient(app):
        SessionLocal = app.state.session_factory
        with SessionLocal() as db:
            with db.begin():
                ensure_demo_seed_data(db)

        try:
            res = persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                issues_payload=data["issues"],
                client_account_ids=set(data["client_account_ids"]),
                downloaded_by_att_id={"att-2001": dl_png, "att-2002": dl_pdf},
            )
            assert res.comments_upserted == 3
            assert res.attachments_upserted == 3
            assert res.reconciled_deleted == 0
            assert res.extraction_jobs_queued == 2  # att-2001 + att-2002; att-2003 is unsupported

            # Idempotent rerun queues 0 new jobs
            res_again = persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                issues_payload=data["issues"],
                client_account_ids=set(data["client_account_ids"]),
                downloaded_by_att_id={"att-2001": dl_png, "att-2002": dl_pdf},
            )
            assert res_again.extraction_jobs_queued == 0

            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(
                        db, "demo-payment", ("payment-reader", "payment-internal", "default")
                    )
                    comments = {
                        c.comment_id: c
                        for c in db.execute(
                            select(JiraComment).where(JiraComment.issue_key == "PAY-104")
                        ).scalars()
                    }
                    assert comments["10001"].author_role == "client"
                    assert comments["10002"].author_role == "commenter"
                    assert comments["10002"].visibility_type == "role"
                    assert comments["10002"].visibility_value == "Developers"
                    assert comments["10002"].jsd_public is False
                    assert comments["10003"].author_role == "commenter"

                    atts = {
                        a.attachment_id: a
                        for a in db.execute(
                            select(JiraAttachment).where(JiraAttachment.issue_key == "PAY-104")
                        ).scalars()
                    }
                    assert atts["att-2001"].comment_id == "10001"
                    assert atts["att-2001"].extraction_status == "pending"
                    assert atts["att-2002"].comment_id is None  # unassociated remains issue-level
                    assert atts["att-2002"].extraction_status == "pending"
                    assert atts["att-2003"].extraction_status == "unsupported"

                    jobs = (
                        db.execute(
                            select(IndexJob).where(
                                IndexJob.workspace_id == "demo-payment",
                                IndexJob.job_type == "extract_attachment",
                            )
                        )
                        .scalars()
                        .all()
                    )
                    assert len(jobs) == 2

            # RLS isolation: wrong workspace sees 0 rows
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-restricted", ("restricted-reader", "default"))
                    assert db.execute(select(JiraComment)).scalars().all() == []
                    assert db.execute(select(JiraAttachment)).scalars().all() == []

            # Same-workspace ACL isolation: restricted comment + associated attachment hidden
            restricted_issue = {
                "issue_key": "PAY-999",
                "project_key": "PAY",
                "access_scope_key": "payment-internal",
                "comments": [
                    {
                        "comment_id": "19999",
                        "author_name": "SecOps Lead",
                        "author_account_id": "sec-acc-1",
                        "jsd_public": False,
                        "visibility": {"type": "role", "value": "Security"},
                        "created_at": "2026-11-24T12:00:00Z",
                        "updated_at": "2026-11-24T12:00:00Z",
                        "body_text": "Restricted internal audit note.",
                        "verified_attachment_ids": ["att-9999"],
                    }
                ],
                "attachments": [
                    {
                        "attachment_id": "att-9999",
                        "filename": "internal-audit.txt",
                        "mime_type": "text/plain",
                        "size_bytes": 32,
                        "author_name": "SecOps Lead",
                        "content_url": "https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/9999",
                        "created_at": "2026-11-24T12:00:00Z",
                    }
                ],
            }
            persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "payment-internal", "default"),
                issues_payload=[restricted_issue],
            )
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    assert (
                        db.execute(
                            select(JiraComment).where(JiraComment.issue_key == "PAY-999")
                        )
                        .scalars()
                        .all()
                        == []
                    )
                    assert (
                        db.execute(
                            select(JiraAttachment).where(JiraAttachment.issue_key == "PAY-999")
                        )
                        .scalars()
                        .all()
                        == []
                    )
                    assert (
                        db.execute(
                            select(SourceRecord).where(
                                SourceRecord.external_id.like("jira-%:PAY-999:%")
                            )
                        )
                        .scalars()
                        .all()
                        == []
                    )

            # Reconciliation: remove comment 10003 and attachment att-2003
            trimmed_issue = {
                **data["issues"][0],
                "comments": data["issues"][0]["comments"][:2],
                "attachments": data["issues"][0]["attachments"][:2],
            }
            rec_res = persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                issues_payload=[trimmed_issue],
                client_account_ids=set(data["client_account_ids"]),
                downloaded_by_att_id={"att-2001": dl_png, "att-2002": dl_pdf},
            )
            assert rec_res.reconciled_deleted == 2
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(
                        db, "demo-payment", ("payment-reader", "payment-internal", "default")
                    )
                    c10003 = db.execute(
                        select(JiraComment).where(JiraComment.comment_id == "10003")
                    ).scalar_one()
                    a2003 = db.execute(
                        select(JiraAttachment).where(JiraAttachment.attachment_id == "att-2003")
                    ).scalar_one()
                    assert c10003.is_deleted is True
                    assert a2003.is_deleted is True
        finally:
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(
                        db, "demo-payment", ("payment-reader", "payment-internal", "default")
                    )
                    db.execute(
                        delete(IndexJob).where(
                            IndexJob.workspace_id == "demo-payment",
                            IndexJob.job_type == "extract_attachment",
                        )
                    )
                    db.execute(
                        delete(JiraAttachment).where(
                            JiraAttachment.workspace_id == "demo-payment"
                        )
                    )
                    db.execute(
                        delete(JiraComment).where(
                            JiraComment.workspace_id == "demo-payment"
                        )
                    )
                    sr_ids = (
                        db.execute(
                            select(SourceRecord.id).where(
                                SourceRecord.workspace_id == "demo-payment",
                                SourceRecord.external_id.like("jira-%"),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if sr_ids:
                        for sr in db.execute(
                            select(SourceRecord).where(SourceRecord.id.in_(sr_ids))
                        ).scalars():
                            sr.current_revision_id = None
                        db.flush()
                        db.execute(delete(SourceRevision).where(SourceRevision.record_id.in_(sr_ids)))
                        db.execute(delete(SourceRecord).where(SourceRecord.id.in_(sr_ids)))
