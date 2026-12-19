"""Module 26B Phase 2: Live read-only sync, download, OCR, indexing, & bounded Gemini test."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.service import ensure_demo_seed_data
from app.chunking.service import chunk_workspace_records
from app.chunking.token_budget import DualTokenizerBudgeter, HFJsonTokenizer
from app.config import get_settings
from app.connectors.github_activity import (
    fetch_github_activity_live,
    persist_github_activity_bundle,
)
from app.connectors.jira_attachments import (
    download_jira_attachment,
    fetch_paginated_jira_comments,
    persist_jira_comments_and_attachments,
)
from app.delivery.episodes import build_workspace_episodes, list_authorized_episodes
from app.embeddings.indexing import index_workspace_chunks
from app.embeddings.provider import BgeSmallOnnxProvider
from app.extraction import create_attachment_extraction_handler
from app.generation.orchestrator import execute_rag_query
from app.generation.providers import build_llm_provider
from app.jobs.queue import run_worker_once
from app.main import create_app
from app.retrieval.reranker import MiniLmOnnxReranker
from app.storage.models import JiraAttachment, Principal
from app.storage.rls import set_rls_context

ROOT = Path(__file__).resolve().parents[2]


def sync_and_index_live(
    SessionLocal, settings, *, budgeter=None, embedder=None
) -> dict[str, Any]:
    """Read-only live GitHub + Jira sync, attachment download, OCR, chunking, and indexing."""
    gh_read = os.environ["GITHUB_READ_TOKEN"].strip()
    jr_read = os.environ["JIRA_READ_TOKEN"].strip()
    jr_email = os.environ["JIRA_USER_EMAIL"].strip()
    jr_cloud = os.environ["JIRA_CLOUD_ID"].strip()

    bundle = fetch_github_activity_live(
        repository="Nithesraa/sarathi-payment-demo",
        branch="pilot/pay-104-activity",
        token=gh_read,
        allowed_repositories=("Nithesraa/sarathi-payment-demo",),
        allowed_branches=("pilot/pay-104-activity", "main"),
        allowed_environments=("staging", "production"),
        is_synthetic=True,
    )
    gh_res = persist_github_activity_bundle(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        access_scope_key="payment-reader",
        bundle=bundle,
    )

    # 2. Live Jira PAY-1 comments + attachments sync using JIRA_READ_TOKEN
    j_auth = "Basic " + base64.b64encode(f"{jr_email}:{jr_read}".encode()).decode()
    j_hdr = {"Authorization": j_auth, "Accept": "application/json"}
    j_base = f"https://api.atlassian.com/ex/jira/{jr_cloud}"
    allowed_origins = (
        "https://api.atlassian.com",
        "https://nithesraa006-1796886487744.atlassian.net",
        "https://api.media.atlassian.com",
        "https://media.atlassian.com",
    )

    with httpx.Client(timeout=20.0) as client:
        raw_comments = fetch_paginated_jira_comments(
            client, base_url=j_base, issue_key="PAY-1", headers=j_hdr
        )
        r_iss = client.get(
            f"{j_base}/rest/api/3/issue/PAY-1",
            params={"fields": "attachment"},
            headers=j_hdr,
        )
        r_iss.raise_for_status()
        raw_atts = r_iss.json().get("fields", {}).get("attachment") or []

    norm_comments: list[dict[str, Any]] = []
    client_ids: set[str] = set()
    for c in raw_comments:
        acc = (c.get("author") or {}).get("accountId")
        body_adf = c.get("body")
        # Mark synthetic client feedback comment as verified synthetic client
        if "Synthetic Demo Client Feedback" in json.dumps(body_adf or ""):
            if acc:
                client_ids.add(str(acc))
        norm_comments.append(
            {
                "comment_id": str(c["id"]),
                "author_name": str((c.get("author") or {}).get("displayName") or "Unknown"),
                "author_account_id": acc,
                "jsd_public": True,
                "created_at": c.get("created"),
                "updated_at": c.get("updated"),
                "body_adf": body_adf,
                "verified_attachment_ids": [],
                "source_url": (
                    "https://nithesraa006-1796886487744.atlassian.net"
                    f"/browse/PAY-1?focusedCommentId={c['id']}"
                ),
            }
        )

    norm_atts: list[dict[str, Any]] = []
    downloaded_map: dict[str, Any] = {}
    for a in raw_atts:
        aid = str(a["id"])
        fname = str(a["filename"])
        mime = str(a.get("mimeType") or "application/octet-stream")
        content_url = str(a["content"])
        dl = download_jira_attachment(
            content_url=content_url,
            filename=fname,
            mime_type=mime,
            workspace_id="demo-payment",
            allowed_origins=allowed_origins,
            auth_headers={"Authorization": j_auth},
        )
        downloaded_map[aid] = dl
        norm_atts.append(
            {
                "attachment_id": aid,
                "filename": fname,
                "mime_type": mime,
                "size_bytes": a.get("size", dl.size_bytes),
                "author_name": (a.get("author") or {}).get("displayName"),
                "content_url": content_url,
                "created_at": a.get("created"),
            }
        )

    jr_res = persist_jira_comments_and_attachments(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        issues_payload=[
            {
                "issue_key": "PAY-104",
                "project_key": "PAY",
                "access_scope_key": "payment-reader",
                "comments": norm_comments,
                "attachments": norm_atts,
            }
        ],
        client_account_ids=client_ids,
        downloaded_by_att_id=downloaded_map,
        is_synthetic=True,
    )

    # 3. Extract + OCR + chunk + index + link + episodes
    budgeter = budgeter or DualTokenizerBudgeter(
    HFJsonTokenizer(settings.dense_model),
    HFJsonTokenizer(settings.reranker_model),
    )
    embedder = embedder or BgeSmallOnnxProvider()

    handler = create_attachment_extraction_handler(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        is_synthetic=True,
        auto_index=True,
        budgeter=budgeter,
        embedder=embedder,
    )
    jobs_ran = 0
    while run_worker_once(
        SessionLocal,
        worker_id="mod26b-live-worker",
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        handler=handler,
        settings=settings,
    ):
        jobs_ran += 1

    chunk_workspace_records(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        budgeter=budgeter,
    )
    index_workspace_chunks(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        provider=embedder,
    )
    with SessionLocal() as db:
        with db.begin():
            set_rls_context(db, "demo-payment", ("payment-reader", "default"))
            build_workspace_episodes(
                db, workspace_id="demo-payment", scope_keys=("payment-reader", "default")
            )
            eps = list_authorized_episodes(
                db,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                issue_key="PAY-104",
            )
            att_rows = (
                db.execute(
                    select(JiraAttachment).where(
                        JiraAttachment.workspace_id == "demo-payment",
                        JiraAttachment.is_deleted.is_(False),
                    )
                )
                .scalars()
                .all()
            )
            att_summary = [
                {
                    "filename": r.filename,
                    "status": r.extraction_status,
                    "method": r.extraction_method,
                    "pages": r.page_count,
                }
                for r in att_rows
            ]

    # 4. Idempotent re-sync check (0 duplicate extraction jobs)
    jr_res_2 = persist_jira_comments_and_attachments(
        SessionLocal,
        workspace_id="demo-payment",
        scope_keys=("payment-reader", "default"),
        issues_payload=[
            {
                "issue_key": "PAY-104",
                "project_key": "PAY",
                "access_scope_key": "payment-reader",
                "comments": norm_comments,
                "attachments": norm_atts,
            }
        ],
        client_account_ids=client_ids,
        downloaded_by_att_id=downloaded_map,
        is_synthetic=True,
    )

    return {
    "github_sync": {
        "commits": gh_res.commits_upserted,
        "prs": gh_res.prs_upserted,
        "checks_and_statuses": gh_res.checks_upserted,
        "deployments": gh_res.deployments_upserted,
    },
    "jira_sync": {
        "comments": jr_res.comments_upserted,
        "attachments": jr_res.attachments_upserted,
        "jobs_queued_first": jr_res.extraction_jobs_queued,
        "jobs_queued_resync": jr_res_2.extraction_jobs_queued,
        "jobs_executed": jobs_ran,
    },
    "attachments_extracted": att_summary,
    "episode_pay104_deployments": (
        eps[0].summary.get("recorded_state") if eps else None
    ),
    }


def main() -> None:
    load_dotenv(ROOT / ".env")
    settings = get_settings()
    app = create_app(settings)
    with TestClient(app):
        SessionLocal = app.state.session_factory
        with SessionLocal() as db:
            with db.begin():
                ensure_demo_seed_data(db)
                principal_id = db.execute(
                    select(Principal.id).where(Principal.username == "demo-analyst")
                ).scalar_one()

        budgeter = DualTokenizerBudgeter(
            HFJsonTokenizer(settings.dense_model),
            HFJsonTokenizer(settings.reranker_model),
        )
        embedder = BgeSmallOnnxProvider()
        reranker = MiniLmOnnxReranker()
        sync_out = sync_and_index_live(
            SessionLocal, settings, budgeter=budgeter, embedder=embedder
        )

        # Bounded live Gemini + exact SQL verification
        gemini = build_llm_provider(settings)
        live_questions = [
            "Has PAY-104 been deployed to production?",
            "What error is shown in checkout-timeout-error.png attached to PAY-1?",
            "What requirements are mentioned in merchant-requirements.pdf?",
            "What feedback did the client provide for PAY-104?",
        ]
        gemini_outputs: list[dict[str, Any]] = []
        for q in live_questions:
            out, _ = execute_rag_query(
                SessionLocal,
                settings=settings,
                principal_id=principal_id,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                question=q,
                embedding_provider=embedder,
                reranker=reranker,
                llm_provider=gemini,
            )
            gemini_outputs.append(
                {
                    "question": q,
                    "status": out.status,
                    "route": out.route,
                    "provider": out.generation.get("provider"),
                    "claims": [c.text for c in out.claims],
                    "limitations": out.limitations,
                    "citations": [
                        {
                            "id": c.id,
                            "source": c.source_type,
                            "title": c.title,
                            "loc": c.source_locator,
                        }
                        for c in out.citations
                    ],
                }
            )

        print(
            json.dumps(
                {
                    **sync_out,
                    "gemini_outputs": gemini_outputs,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
