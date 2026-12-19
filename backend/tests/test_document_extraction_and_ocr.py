"""Module 24 tests: local document extraction, OCR accuracy, safety limits, and durable worker."""

from __future__ import annotations

import hashlib
import time
import tracemalloc
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pypdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.auth.service import ensure_demo_seed_data
from app.config import PROJECT_ROOT, get_settings
from app.connectors.jira_attachments import (
    DownloadedAttachment,
    persist_jira_comments_and_attachments,
)
from app.extraction import (
    ExtractionError,
    create_attachment_extraction_handler,
    extract_attachment_file,
)
from app.jobs.queue import run_worker_once
from app.main import create_app
from app.storage.models import (
    IndexJob,
    JiraAttachment,
    JiraComment,
    SourceRecord,
    SourceRevision,
)
from app.storage.rls import set_rls_context

FIXTURE_DIR = PROJECT_ROOT / "fixtures" / "jira" / "demo-payment" / "attachments"


def _levenshtein(a: list[str] | str, b: list[str] | str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (ca != cb)))
        prev = curr
    return prev[-1]


def _cer(expected: str, actual: str) -> float:
    exp = " ".join(expected.split())
    act = " ".join(actual.split())
    return _levenshtein(exp, act) / max(1, len(exp))


def _wer(expected: str, actual: str) -> float:
    exp_w = expected.split()
    act_w = actual.split()
    return _levenshtein(exp_w, act_w) / max(1, len(exp_w))


def test_extractors_and_ocr_accuracy_on_synthetic_fixtures():
    tracemalloc.start()
    t0 = time.perf_counter()

    txt_res = extract_attachment_file(
        FIXTURE_DIR / "payment-notes.txt",
        mime_type="text/plain",
        filename="payment-notes.txt",
    )
    assert txt_res.extraction_method == "native_text"
    assert "Sandbox credentials must be provisioned before Friday release." in txt_res.combined_text

    md_res = extract_attachment_file(
        FIXTURE_DIR / "qa-acceptance.md",
        mime_type="text/markdown",
        filename="qa-acceptance.md",
    )
    assert md_res.extraction_method == "markdown_text"
    assert "Verify 504 timeout retry backoff" in md_res.combined_text

    csv_res = extract_attachment_file(
        FIXTURE_DIR / "gateway-errors.csv",
        mime_type="text/csv",
        filename="gateway-errors.csv",
    )
    assert csv_res.extraction_method == "csv_text"
    assert "PAY-104 | GATEWAY_504 | high" in csv_res.combined_text

    docx_res = extract_attachment_file(
        FIXTURE_DIR / "client-feedback.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="client-feedback.docx",
    )
    assert docx_res.extraction_method == "docx_text"
    assert "Client confirmed staging checkout must recover from 504" in docx_res.combined_text
    assert "[Table 1]" in docx_res.combined_text
    assert "Sandbox Auth | Aarav Mehta | Blocked" in docx_res.combined_text

    # Hybrid PDF: Page 1 native pypdf_text, Page 2 scanned ocr_tesseract, no duplicate text
    pdf_res = extract_attachment_file(
        FIXTURE_DIR / "merchant-requirements.pdf",
        mime_type="application/pdf",
        filename="merchant-requirements.pdf",
    )
    assert pdf_res.page_count == 2
    assert pdf_res.extraction_method == "hybrid_pdf"
    assert pdf_res.pages[0].page_number == 1
    assert pdf_res.pages[0].extraction_method == "pypdf_text"
    assert "HMAC-SHA256 signatures" in pdf_res.pages[0].text
    assert pdf_res.pages[0].text.count("HMAC-SHA256") == 1
    assert pdf_res.pages[1].page_number == 2
    assert pdf_res.pages[1].extraction_method == "ocr_tesseract"
    assert pdf_res.pages[1].ocr_confidence is not None
    assert len(pdf_res.pages[1].bounding_boxes) > 0
    assert "SCANNED ADDENDUM" in pdf_res.pages[1].text.upper()

    # PNG OCR accuracy check
    png_expected = "PAY-104 CHECKOUT TIMEOUT 504 SANDBOX CREDENTIALS MISSING RETRY BACKOFF REQUIRED"
    png_res = extract_attachment_file(
        FIXTURE_DIR / "checkout-timeout-error.png",
        mime_type="image/png",
        filename="checkout-timeout-error.png",
    )
    assert png_res.extraction_method == "ocr_tesseract"
    assert png_res.pages[0].ocr_confidence is not None and png_res.pages[0].ocr_confidence > 60.0
    assert len(png_res.pages[0].bounding_boxes) >= 5
    assert _cer(png_expected, png_res.pages[0].text) < 0.10
    assert _wer(png_expected, png_res.pages[0].text) < 0.15

    # JPEG OCR accuracy check
    jpg_expected = "PAY-106 STAGING WEBHOOK FAILED ERROR CODE GATEWAY_AUTH_401"
    jpg_res = extract_attachment_file(
        FIXTURE_DIR / "staging-webhook-log.jpg",
        mime_type="image/jpeg",
        filename="staging-webhook-log.jpg",
    )
    assert jpg_res.extraction_method == "ocr_tesseract"
    assert _cer(jpg_expected, jpg_res.pages[0].text) < 0.10

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert elapsed_ms < 25_000.0
    assert peak_bytes < 150 * 1024 * 1024  # < 150 MB Python traced heap


def test_extraction_safety_guards_corrupt_encrypted_unsupported_and_bombs(tmp_path: Path):
    # 1. Legacy .doc explicitly unsupported
    doc_path = tmp_path / "legacy.doc"
    doc_path.write_bytes(b"\xd0\xcf\x11\xe0legacy")
    with pytest.raises(ExtractionError, match="unsupported"):
        extract_attachment_file(doc_path, mime_type="application/msword", filename="legacy.doc")

    # 2. Corrupt PNG
    bad_png = tmp_path / "bad.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\nCORRUPT")
    with pytest.raises(ExtractionError, match="Corrupt|invalid"):
        extract_attachment_file(bad_png, mime_type="image/png", filename="bad.png")

    # 3. Encrypted PDF
    enc_pdf = tmp_path / "encrypted.pdf"
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt("secret")
    with open(enc_pdf, "wb") as f:
        writer.write(f)
    with pytest.raises(ExtractionError, match="Encrypted PDF"):
        extract_attachment_file(enc_pdf, mime_type="application/pdf", filename="encrypted.pdf")

    # 4. Decompression bomb DOCX (> MAX_DECOMPRESSED_BYTES)
    bomb_docx = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "A" * (21 * 1024 * 1024))
    with pytest.raises(ExtractionError, match="decompressed size"):
        extract_attachment_file(
            bomb_docx,
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            filename="bomb.docx",
        )

    # 5. Oversized file (> 5 MB)
    huge_txt = tmp_path / "huge.txt"
    huge_txt.write_bytes(b"X" * (5 * 1024 * 1024 + 10))
    with pytest.raises(ExtractionError, match="exceeds"):
        extract_attachment_file(huge_txt, mime_type="text/plain", filename="huge.txt")


def test_durable_worker_extraction_dedup_revision_deletion_and_retry(tmp_path: Path):
    settings = get_settings()
    app = create_app(settings)

    png_path = FIXTURE_DIR / "checkout-timeout-error.png"
    png_bytes = png_path.read_bytes()
    png_sha = hashlib.sha256(png_bytes).hexdigest()

    corrupt_path = tmp_path / "corrupt.png"
    corrupt_path.write_bytes(b"\x89PNG\r\n\x1a\nBADDATA")
    corrupt_sha = hashlib.sha256(corrupt_path.read_bytes()).hexdigest()

    issue_payload = {
        "issue_key": "PAY-104",
        "project_key": "PAY",
        "access_scope_key": "payment-reader",
        "comments": [
            {
                "comment_id": "24001",
                "author_name": "Priya Nair (Client)",
                "author_account_id": "client-acc-1",
                "jsd_public": True,
                "visibility": None,
                "created_at": "2026-12-18T10:00:00Z",
                "updated_at": "2026-12-18T10:00:00Z",
                "body_text": "See attached timeout screenshot.",
                "verified_attachment_ids": ["att-2401"],
            }
        ],
        "attachments": [
            {
                "attachment_id": "att-2401",
                "filename": "checkout-timeout-error.png",
                "mime_type": "image/png",
                "size_bytes": len(png_bytes),
                "author_name": "Priya Nair (Client)",
                "content_url": "https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/2401",
                "created_at": "2026-12-18T10:00:00Z",
            },
            {
                "attachment_id": "att-2402",
                "filename": "corrupt.png",
                "mime_type": "image/png",
                "size_bytes": corrupt_path.stat().st_size,
                "author_name": "Priya Nair (Client)",
                "content_url": "https://nithesraa006-1796886487744.atlassian.net/rest/api/3/attachment/content/2402",
                "created_at": "2026-12-18T10:01:00Z",
            },
        ],
    }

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
                issues_payload=[issue_payload],
                client_account_ids={"client-acc-1"},
                downloaded_by_att_id={
                    "att-2401": DownloadedAttachment(
                        sha256=png_sha,
                        size_bytes=len(png_bytes),
                        storage_path=str(png_path),
                    ),
                    "att-2402": DownloadedAttachment(
                        sha256=corrupt_sha,
                        size_bytes=corrupt_path.stat().st_size,
                        storage_path=str(corrupt_path),
                    ),
                },
            )
            assert res.extraction_jobs_queued == 2

            handler = create_attachment_extraction_handler(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                is_synthetic=False,  # Real/unapproved extracted content is NOT marked synthetic
            )

            # Run worker sequentially: 1st extracts att-2401, 2nd fails att-2402 (retrying)
            assert run_worker_once(
                SessionLocal,
                worker_id="extract-worker-1",
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                handler=handler,
                settings=settings,
                now_fn=lambda: datetime.now(UTC),
            )
            assert run_worker_once(
                SessionLocal,
                worker_id="extract-worker-1",
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                handler=handler,
                settings=settings,
                now_fn=lambda: datetime.now(UTC),
            )

            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    att1 = db.execute(
                        select(JiraAttachment).where(JiraAttachment.attachment_id == "att-2401")
                    ).scalar_one()
                    assert att1.extraction_status == "completed"
                    assert att1.extraction_method == "ocr_tesseract"
                    assert att1.page_count == 1
                    assert att1.extracted_record_id is not None

                    ext_rec = db.get(SourceRecord, att1.extracted_record_id)
                    assert ext_rec is not None and ext_rec.is_deleted is False
                    ext_rev = db.get(SourceRevision, ext_rec.current_revision_id)
                    assert ext_rev is not None
                    assert ext_rev.raw_payload["is_synthetic"] is False
                    assert ext_rev.raw_payload["comment_id"] == "24001"
                    assert ext_rev.raw_payload["attachment_id"] == "att-2401"
                    assert "TIMEOUT 504" in ext_rev.normalized_text.upper()

                    att2 = db.execute(
                        select(JiraAttachment).where(JiraAttachment.attachment_id == "att-2402")
                    ).scalar_one()
                    assert att2.extraction_status == "failed"
                    assert att2.extracted_record_id is None
                    assert att2.extraction_error is not None

                    job2 = db.execute(
                        select(IndexJob).where(
                            IndexJob.workspace_id == "demo-payment",
                            IndexJob.idempotency_key.like("extract:demo-payment:att-2402:%"),
                        )
                    ).scalar_one()
                    assert job2.status == "retrying"
                    assert job2.attempt_count == 1

            # Fix corrupt file and simulate retry after backoff -> completes cleanly
            corrupt_path.write_bytes(png_bytes)
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    job2 = db.execute(
                        select(IndexJob).where(
                            IndexJob.workspace_id == "demo-payment",
                            IndexJob.idempotency_key.like("extract:demo-payment:att-2402:%"),
                        )
                    ).scalar_one()
                    job2.next_run_at = datetime(2020, 1, 1, tzinfo=UTC)

            assert run_worker_once(
                SessionLocal,
                worker_id="extract-worker-1",
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                handler=handler,
                settings=settings,
                now_fn=lambda: datetime.now(UTC),
            )
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    att2 = db.execute(
                        select(JiraAttachment).where(JiraAttachment.attachment_id == "att-2402")
                    ).scalar_one()
                    assert att2.extraction_status == "completed"

            # Deletion reconciliation tombstones extracted SourceRecord
            persist_jira_comments_and_attachments(
                SessionLocal,
                workspace_id="demo-payment",
                scope_keys=("payment-reader", "default"),
                issues_payload=[{**issue_payload, "attachments": issue_payload["attachments"][:1]}],
                client_account_ids={"client-acc-1"},
                downloaded_by_att_id={
                    "att-2401": DownloadedAttachment(
                        sha256=png_sha,
                        size_bytes=len(png_bytes),
                        storage_path=str(png_path),
                    )
                },
            )
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
                    att2 = db.execute(
                        select(JiraAttachment).where(JiraAttachment.attachment_id == "att-2402")
                    ).scalar_one()
                    assert att2.is_deleted is True
                    ext_sr2 = db.get(SourceRecord, att2.extracted_record_id)
                    assert ext_sr2 is not None and ext_sr2.is_deleted is True
        finally:
            with SessionLocal() as db:
                with db.begin():
                    set_rls_context(db, "demo-payment", ("payment-reader", "default"))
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
