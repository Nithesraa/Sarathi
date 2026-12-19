"""Extraction service and durable extract_attachment worker integration."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.extraction.base import (
    DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    DocumentExtractor,
    ExtractionError,
    ExtractionResult,
)
from app.extraction.extractors import (
    DocxExtractor,
    ImageOcrExtractor,
    PdfExtractor,
    TextExtractor,
)
from app.storage.ids import deterministic_record_id, sha256_text
from app.storage.models import Chunk, IndexJob, JiraAttachment, SourceRecord, SourceRevision
from app.storage.rls import set_rls_context

DEFAULT_EXTRACTORS: tuple[DocumentExtractor, ...] = (
    TextExtractor(),
    ImageOcrExtractor(),
    PdfExtractor(),
    DocxExtractor(),
)


def extract_attachment_file(
    file_path: Path,
    *,
    mime_type: str,
    filename: str,
    timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    extractors: tuple[DocumentExtractor, ...] = DEFAULT_EXTRACTORS,
) -> ExtractionResult:
    """Dispatch attachment extraction to the matching pluggable extractor."""
    norm_mime = mime_type.split(";")[0].strip().lower()
    if norm_mime == "application/msword" or Path(filename).suffix.lower() == ".doc":
        raise ExtractionError(f"Legacy .doc format is explicitly unsupported: '{filename}'")

    for extractor in extractors:
        if extractor.supports(norm_mime, filename):
            return extractor.extract(
                file_path,
                mime_type=norm_mime,
                filename=filename,
                timeout_seconds=timeout_seconds,
            )

    raise ExtractionError(f"Unsupported attachment format '{norm_mime}' for '{filename}'")


def invalidate_attachment_extracted_evidence(
    session: Session,
    *,
    attachment: JiraAttachment,
) -> None:
    """Tombstone extracted SourceRecord and mark any derived Chunks deleted."""
    if attachment.extracted_record_id is None:
        return
    rec = session.get(SourceRecord, attachment.extracted_record_id)
    if rec is not None:
        rec.is_deleted = True
    session.execute(
        update(Chunk)
        .where(Chunk.record_id == attachment.extracted_record_id)
        .values(is_deleted=True, status="stale")
    )


def _upsert_extracted_attachment_record(
    session: Session,
    *,
    attachment: JiraAttachment,
    result: ExtractionResult,
    is_synthetic: bool,
) -> tuple[SourceRecord, int]:
    """Persist extracted attachment text & page metadata into SourceRecord/SourceRevision."""
    external_id = f"jira-attachment-text:{attachment.issue_key}:{attachment.attachment_id}"
    rec_id = deterministic_record_id(attachment.workspace_id, "jira", external_id)
    rec = session.get(SourceRecord, rec_id)
    content_hash = sha256_text(result.combined_text)
    now = datetime.now(UTC)

    pages_payload: list[dict[str, Any]] = [
        {
            "page_number": p.page_number,
            "extraction_method": p.extraction_method,
            "ocr_confidence": p.ocr_confidence,
            "bounding_boxes": p.bounding_boxes,
            "text": p.text,
        }
        for p in result.pages
    ]
    raw_payload: dict[str, Any] = {
        "record_subtype": "jira_attachment_extracted",
        "is_synthetic": is_synthetic,
        "issue_key": attachment.issue_key,
        "comment_id": attachment.comment_id,
        "attachment_id": attachment.attachment_id,
        "filename": attachment.filename,
        "mime_type": attachment.mime_type,
        "attachment_sha256": attachment.sha256,
        "extraction_method": result.extraction_method,
        "page_count": result.page_count,
        "source_url": attachment.source_url,
        "pages": pages_payload,
    }
    header = (
        f"Jira Attachment Extracted Content: {attachment.filename} "
        f"(Issue: {attachment.issue_key}, Attachment: {attachment.attachment_id}"
        + (f", Comment: {attachment.comment_id}" if attachment.comment_id else "")
        + f", Method: {result.extraction_method}, Pages: {result.page_count})\n"
        f"Source URL: {attachment.source_url or 'N/A'}\n\n"
    )
    normalized_text = header + result.combined_text

    if rec is None:
        rec = SourceRecord(
            id=rec_id,
            workspace_id=attachment.workspace_id,
            source_type="jira",
            external_id=external_id,
            project_key=attachment.issue_key.split("-")[0],
            title=f"{attachment.issue_key} attachment text: {attachment.filename}"[:512],
            origin_url=attachment.source_url,
            access_scope_key=attachment.access_scope_key,
            is_deleted=False,
        )
        session.add(rec)
        session.flush()
        rev = SourceRevision(
            id=uuid.uuid4(),
            workspace_id=attachment.workspace_id,
            record_id=rec.id,
            revision_number=1,
            version_hash=content_hash,
            content_hash=content_hash,
            raw_payload=raw_payload,
            normalized_text=normalized_text,
            event_time=attachment.created_at,
            ingested_at=now,
        )
        session.add(rev)
        session.flush()
        rec.current_revision_id = rev.id
        return rec, 1

    rec.is_deleted = False
    rec.access_scope_key = attachment.access_scope_key
    rec.origin_url = attachment.source_url
    cur_rev = (
        session.get(SourceRevision, rec.current_revision_id) if rec.current_revision_id else None
    )
    if cur_rev is None or cur_rev.content_hash != content_hash:
        next_num = (cur_rev.revision_number + 1) if cur_rev else 1
        # Mark prior chunks stale when attachment content changes
        session.execute(
            update(Chunk).where(Chunk.record_id == rec.id).values(is_deleted=True, status="stale")
        )
        rev = SourceRevision(
            id=uuid.uuid4(),
            workspace_id=attachment.workspace_id,
            record_id=rec.id,
            revision_number=next_num,
            version_hash=content_hash,
            content_hash=content_hash,
            raw_payload=raw_payload,
            normalized_text=normalized_text,
            event_time=attachment.created_at,
            ingested_at=now,
        )
        session.add(rev)
        session.flush()
        rec.current_revision_id = rev.id
        return rec, next_num

    return rec, cur_rev.revision_number


def process_attachment_extraction_job(
    session_factory: sessionmaker[Session],
    *,
    job: IndexJob,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    is_synthetic: bool = False,
    timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    auto_index: bool = True,
    budgeter: Any = None,
    embedder: Any = None,
) -> tuple[int, int]:
    """Execute one extract_attachment IndexJob with duplicate prevention & failure tracking."""
    idem = job.idempotency_key or ""
    parts = idem.split(":")
    if len(parts) < 4 or parts[0] != "extract":
        raise ExtractionError(f"Invalid extract_attachment idempotency_key: '{idem}'")
    attachment_id = parts[2]

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            att = session.execute(
                select(JiraAttachment).where(
                    JiraAttachment.workspace_id == workspace_id,
                    JiraAttachment.attachment_id == attachment_id,
                )
            ).scalar_one_or_none()
            if att is None:
                raise ExtractionError(f"Attachment '{attachment_id}' not found or unauthorized")
            if att.is_deleted:
                invalidate_attachment_extracted_evidence(session, attachment=att)
                return 1, 0
            if (
                att.extraction_status == "completed"
                and att.extracted_record_id is not None
                and f":{att.sha256 or 'nosha'}" in idem
            ):
                # Duplicate prevention: already extracted for this exact SHA-256
                return 1, 1
            if not att.storage_path:
                raise ExtractionError(f"Attachment '{attachment_id}' has no local storage_path")
            file_path = Path(att.storage_path)
            mime_type = att.mime_type
            filename = att.filename

    try:
        result = extract_attachment_file(
            file_path,
            mime_type=mime_type,
            filename=filename,
            timeout_seconds=timeout_seconds,
        )
    except Exception as exc:
        with session_factory() as session:
            with session.begin():
                set_rls_context(session, workspace_id, scope_keys)
                att = session.execute(
                    select(JiraAttachment).where(
                        JiraAttachment.workspace_id == workspace_id,
                        JiraAttachment.attachment_id == attachment_id,
                    )
                ).scalar_one_or_none()
                if att is not None:
                    att.extraction_status = "failed"
                    att.extraction_error = str(exc)[:500]
                    invalidate_attachment_extracted_evidence(session, attachment=att)
        raise

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            att = session.execute(
                select(JiraAttachment).where(
                    JiraAttachment.workspace_id == workspace_id,
                    JiraAttachment.attachment_id == attachment_id,
                )
            ).scalar_one()
            rec, _ = _upsert_extracted_attachment_record(
                session,
                attachment=att,
                result=result,
                is_synthetic=is_synthetic,
            )
            att.extraction_status = "completed"
            att.extraction_method = result.extraction_method
            att.page_count = result.page_count
            att.extraction_error = None
            att.extracted_record_id = rec.id
            pages_done = result.page_count

    if auto_index:
        from app.chunking.service import chunk_workspace_records
        from app.chunking.token_budget import DualTokenizerBudgeter, HFJsonTokenizer
        from app.config import get_settings
        from app.embeddings.indexing import index_workspace_chunks
        from app.embeddings.provider import BgeSmallOnnxProvider

        cfg = get_settings()
        active_budgeter = budgeter or DualTokenizerBudgeter(
            HFJsonTokenizer(cfg.dense_model),
            HFJsonTokenizer(cfg.reranker_model),
        )
        active_embedder = embedder or BgeSmallOnnxProvider()
        chunk_workspace_records(
            session_factory,
            workspace_id=workspace_id,
            scope_keys=scope_keys,
            budgeter=active_budgeter,
        )
        index_workspace_chunks(
            session_factory,
            workspace_id=workspace_id,
            scope_keys=scope_keys,
            provider=active_embedder,
        )
    return pages_done, pages_done


def create_attachment_extraction_handler(
    session_factory: sessionmaker[Session],
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    is_synthetic: bool = False,
    timeout_seconds: int = DEFAULT_EXTRACTION_TIMEOUT_SECONDS,
    auto_index: bool = True,
    budgeter: Any = None,
    embedder: Any = None,
) -> Callable[[IndexJob], tuple[int, int]]:
    """Build a handler compatible with app.jobs.queue.run_worker_once."""

    def _handle(job: IndexJob) -> tuple[int, int]:
        if job.job_type != "extract_attachment":
            raise ExtractionError(f"Unsupported job_type '{job.job_type}' for extraction handler")
        return process_attachment_extraction_job(
            session_factory,
            job=job,
            workspace_id=workspace_id,
            scope_keys=scope_keys,
            is_synthetic=is_synthetic,
            timeout_seconds=timeout_seconds,
            auto_index=auto_index,
            budgeter=budgeter,
            embedder=embedder,
        )

    return _handle
