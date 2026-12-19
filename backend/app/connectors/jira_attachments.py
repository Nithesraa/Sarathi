"""Jira paginated comments, client classification, ADF media refs, and attachment downloads."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import ConnectorError, request_with_retry
from app.jobs.queue import enqueue_sync_job
from app.normalization.parsers import adf_to_text, parse_iso_datetime
from app.storage.ids import deterministic_record_id, sha256_text
from app.storage.models import JiraAttachment, JiraComment, SourceRecord, SourceRevision
from app.storage.rls import set_rls_context

DEFAULT_ATTACHMENT_CACHE = Path("D:/sarathi-cache/attachments")
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MB safety limit for 8 GB RAM hardware

SUPPORTED_EXTRACTION_MIMES = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/csv",
        "application/pdf",
        "image/png",
        "image/jpeg",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
)

_MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "application/pdf": (b"%PDF-",),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (b"PK\x03\x04",),
}


def classify_comment_author_role(
    *,
    author_account_id: str | None,
    jsd_public: bool | None,
    client_account_ids: set[str] | frozenset[str],
) -> str:
    """Classify commenter as 'client' only when supported by verified identity mapping."""
    if author_account_id and author_account_id in client_account_ids:
        return "client"
    return "commenter"


def adf_extract_media_refs(adf_node: Any) -> list[dict[str, str]]:
    """Extract embedded ADF media references without assuming ADF media ID == Jira attachment ID."""
    refs: list[dict[str, str]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "media":
                attrs = node.get("attrs") or {}
                refs.append(
                    {
                        "media_id": str(attrs.get("id") or ""),
                        "media_type": str(attrs.get("type") or "file"),
                        "collection": str(attrs.get("collection") or ""),
                        "alt": str(attrs.get("alt") or ""),
                    }
                )
            for child in node.get("content") or []:
                _walk(child)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(adf_node)
    return refs


def _validate_mime_and_signature(mime_type: str, data: bytes) -> None:
    norm_mime = mime_type.split(";")[0].strip().lower()
    if norm_mime in _MAGIC_SIGNATURES:
        sigs = _MAGIC_SIGNATURES[norm_mime]
        if not any(data.startswith(sig) for sig in sigs):
            raise ConnectorError(
                f"Attachment content does not match declared MIME signature '{norm_mime}'"
            )
    elif norm_mime in {"text/plain", "text/markdown", "text/csv"}:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ConnectorError(f"Text attachment '{norm_mime}' is not valid UTF-8") from exc


def _is_permitted_https_url(raw_url: str, allowed_origins: tuple[str, ...]) -> bool:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    origin = f"{parsed.scheme}://{parsed.netloc}".lower()
    return origin in {o.rstrip("/").lower() for o in allowed_origins}


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name.strip())
    return cleaned[:120] or "attachment.bin"


@dataclass(frozen=True)
class DownloadedAttachment:
    """Verified, hashed attachment persisted to isolated cache storage."""

    sha256: str
    size_bytes: int
    storage_path: str


def download_jira_attachment(
    *,
    content_url: str,
    filename: str,
    mime_type: str,
    workspace_id: str,
    allowed_origins: tuple[str, ...],
    auth_headers: dict[str, str],
    max_bytes: int = MAX_ATTACHMENT_BYTES,
    cache_root: Path | None = None,
    transport: httpx.BaseTransport | None = None,
) -> DownloadedAttachment:
    """Securely download a Jira attachment with origin, redirect, size, and signature checks."""
    if not _is_permitted_https_url(content_url, allowed_origins):
        raise ConnectorError(f"Attachment URL origin is not allowlisted: {content_url}")

    current_url = content_url
    current_headers = dict(auth_headers)
    with httpx.Client(timeout=20.0, follow_redirects=False, transport=transport) as client:
        for _ in range(4):
            resp = client.get(current_url, headers=current_headers)
            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = resp.headers.get("Location", "").strip()
                if not loc:
                    raise ConnectorError("Redirect missing Location header")
                next_url = urljoin(current_url, loc)
                if not _is_permitted_https_url(next_url, allowed_origins):
                    raise ConnectorError(
                        f"Blocked redirect to untrusted attachment host: {next_url}"
                    )
                if urlparse(next_url).netloc.lower() != urlparse(current_url).netloc.lower():
                    current_headers.pop("Authorization", None)
                current_url = next_url
                continue
            if resp.status_code in {401, 403}:
                raise ConnectorError(
                    f"Attachment download unauthorized ({resp.status_code})"
                )
            if resp.status_code >= 400:
                raise ConnectorError(f"Attachment download failed ({resp.status_code})")
            raw_bytes = resp.content
            break
        else:
            raise ConnectorError("Too many attachment redirects")

    if len(raw_bytes) > max_bytes:
        raise ConnectorError(
            f"Attachment '{filename}' ({len(raw_bytes)} bytes) exceeds {max_bytes} byte limit"
        )
    _validate_mime_and_signature(mime_type, raw_bytes)

    digest = hashlib.sha256(raw_bytes).hexdigest()
    target_dir = (cache_root or DEFAULT_ATTACHMENT_CACHE) / workspace_id
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_filename(filename)
    final_path = target_dir / f"{digest}_{safe_name}"
    if not final_path.exists():
        fd, tmp_name = tempfile.mkstemp(prefix="dl_", dir=str(target_dir))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw_bytes)
            os.replace(tmp_name, final_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
            raise

    return DownloadedAttachment(
        sha256=digest,
        size_bytes=len(raw_bytes),
        storage_path=str(final_path),
    )


def fetch_paginated_jira_comments(
    client: httpx.Client,
    *,
    base_url: str,
    issue_key: str,
    headers: dict[str, str],
) -> list[dict[str, Any]]:
    """Fetch all paginated Jira Cloud REST v3 comments for an issue."""
    comments: list[dict[str, Any]] = []
    start_at = 0
    max_results = 50
    while True:
        resp = request_with_retry(
            client,
            "GET",
            f"{base_url.rstrip('/')}/rest/api/3/issue/{issue_key}/comment",
            headers=headers,
            params={"startAt": start_at, "maxResults": max_results},
        )
        if resp.status_code in {401, 403}:
            raise ConnectorError(f"Jira comment fetch unauthorized ({resp.status_code})")
        if resp.status_code >= 400:
            raise ConnectorError(f"Jira comment fetch failed ({resp.status_code})")
        payload = resp.json()
        batch = list(payload.get("comments") or [])
        comments.extend(batch)
        total = int(payload.get("total", len(comments)))
        start_at += len(batch)
        if not batch or payload.get("isLast") is True or start_at >= total:
            break
    return comments


def _upsert_jira_subrecord(
    session: Session,
    *,
    workspace_id: str,
    access_scope_key: str,
    external_id: str,
    project_key: str,
    title: str,
    origin_url: str | None,
    normalized_text: str,
    raw_payload: dict[str, Any],
    event_time: datetime | None,
) -> SourceRecord:
    rec_id = deterministic_record_id(workspace_id, "jira", external_id)
    rec = session.get(SourceRecord, rec_id)
    content_hash = sha256_text(normalized_text)
    now = datetime.now(UTC)

    if rec is None:
        rec = SourceRecord(
            id=rec_id,
            workspace_id=workspace_id,
            source_type="jira",
            external_id=external_id,
            project_key=project_key,
            title=title[:512],
            origin_url=origin_url,
            access_scope_key=access_scope_key,
            is_deleted=False,
        )
        session.add(rec)
        session.flush()
        rev = SourceRevision(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            record_id=rec.id,
            revision_number=1,
            version_hash=content_hash,
            content_hash=content_hash,
            raw_payload=raw_payload,
            normalized_text=normalized_text,
            event_time=event_time,
            ingested_at=now,
        )
        session.add(rev)
        session.flush()
        rec.current_revision_id = rev.id
    else:
        rec.is_deleted = False
        rec.title = title[:512]
        rec.origin_url = origin_url
        cur_rev = (
            session.get(SourceRevision, rec.current_revision_id)
            if rec.current_revision_id
            else None
        )
        if cur_rev is not None and cur_rev.content_hash == content_hash:
            if (
                cur_rev.raw_payload.get("is_synthetic") is None
                and raw_payload.get("is_synthetic") is not None
            ):
                cur_rev.raw_payload = {
                    **cur_rev.raw_payload,
                    "is_synthetic": raw_payload["is_synthetic"],
                }
        if cur_rev is None or cur_rev.content_hash != content_hash:
            next_num = (cur_rev.revision_number + 1) if cur_rev else 1
            rev = SourceRevision(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                record_id=rec.id,
                revision_number=next_num,
                version_hash=content_hash,
                content_hash=content_hash,
                raw_payload=raw_payload,
                normalized_text=normalized_text,
                event_time=event_time,
                ingested_at=now,
            )
            session.add(rev)
            session.flush()
            rec.current_revision_id = rev.id
    return rec


@dataclass(frozen=True)
class JiraCommentsAttachmentsResult:
    """Summary of ingested Jira comments, attachments, reconciliations, and extraction jobs."""

    comments_upserted: int
    attachments_upserted: int
    reconciled_deleted: int
    extraction_jobs_queued: int


def persist_jira_comments_and_attachments(
    session_factory: sessionmaker[Session],
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    issues_payload: list[dict[str, Any]],
    client_account_ids: set[str] | frozenset[str] = frozenset(),
    downloaded_by_att_id: dict[str, DownloadedAttachment] | None = None,
    is_synthetic: bool = False,
) -> JiraCommentsAttachmentsResult:
    """Persist Jira comments & attachments, reconcile deletions, and prepare extraction jobs."""
    dl_map = downloaded_by_att_id or {}
    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            c_cnt = a_cnt = rec_del = job_cnt = 0

            for issue in issues_payload:
                issue_key = str(issue["issue_key"]).strip()
                project_key = str(issue.get("project_key") or issue_key.split("-")[0])
                scope_key = str(issue.get("access_scope_key") or "payment-reader")
                if scope_key not in scope_keys:
                    raise ConnectorError(f"Scope '{scope_key}' outside authorized scopes")

                att_to_comment: dict[str, str] = {}
                seen_comment_ids: set[str] = set()
                for c in issue.get("comments") or []:
                    cid = str(c["comment_id"])
                    seen_comment_ids.add(cid)
                    for aid in c.get("verified_attachment_ids") or []:
                        att_to_comment[str(aid)] = cid

                    if c.get("body_adf") is not None:
                        body_text = adf_to_text(c["body_adf"])
                        media_refs = adf_extract_media_refs(c["body_adf"])
                    else:
                        body_text = str(c.get("body_text") or "")
                        media_refs = []

                    vis = c.get("visibility") or {}
                    vis_type = vis.get("type") if isinstance(vis, dict) else None
                    vis_val = vis.get("value") if isinstance(vis, dict) else None
                    jsd_pub = c.get("jsd_public")
                    acc_id = c.get("author_account_id")
                    role = classify_comment_author_role(
                        author_account_id=acc_id,
                        jsd_public=jsd_pub,
                        client_account_ids=client_account_ids,
                    )
                    created_at = parse_iso_datetime(c.get("created_at")) or datetime.now(UTC)
                    updated_at = parse_iso_datetime(c.get("updated_at")) or created_at
                    norm_text = (
                        f"Jira Comment {cid} on {issue_key} ({role}, "
                        f"jsd_public={jsd_pub}, "
                        f"visibility={vis_type or 'none'}:{vis_val or 'none'})\n"
                        f"Author: {c['author_name']} | Created: {created_at.isoformat()}\n"
                        f"Reported Statement: {body_text}"
                    )
                    rec = _upsert_jira_subrecord(
                        session,
                        workspace_id=workspace_id,
                        access_scope_key=scope_key,
                        external_id=f"jira-comment:{issue_key}:{cid}",
                        project_key=project_key,
                        title=f"{issue_key} comment by {c['author_name']} ({role})",
                        origin_url=c.get("source_url"),
                        normalized_text=norm_text,
                        raw_payload={
                            "record_subtype": "jira_comment",
                            "is_synthetic": is_synthetic,
                            "issue_key": issue_key,
                            "author_role": role,
                            "media_refs": media_refs,
                            **c,
                        },
                        event_time=updated_at,
                    )
                    row = session.execute(
                        select(JiraComment).where(
                            JiraComment.workspace_id == workspace_id,
                            JiraComment.issue_key == issue_key,
                            JiraComment.comment_id == cid,
                        )
                    ).scalar_one_or_none()
                    if row is None:
                        session.add(
                            JiraComment(
                                id=uuid.uuid4(),
                                workspace_id=workspace_id,
                                record_id=rec.id,
                                issue_key=issue_key,
                                comment_id=cid,
                                author_name=str(c["author_name"]),
                                author_account_id=acc_id,
                                author_role=role,
                                visibility_type=vis_type,
                                visibility_value=vis_val,
                                jsd_public=jsd_pub,
                                body_text=body_text,
                                source_url=c.get("source_url"),
                                access_scope_key=scope_key,
                                is_deleted=False,
                                created_at=created_at,
                                updated_at=updated_at,
                            )
                        )
                    else:
                        row.is_deleted = False
                        row.author_role = role
                        row.body_text = body_text
                        row.updated_at = updated_at
                    c_cnt += 1

                # Reconcile deleted comments for this issue
                for old_c in (
                    session.execute(
                        select(JiraComment).where(
                            JiraComment.workspace_id == workspace_id,
                            JiraComment.issue_key == issue_key,
                            JiraComment.is_deleted.is_(False),
                        )
                    )
                    .scalars()
                    .all()
                ):
                    if old_c.comment_id not in seen_comment_ids:
                        old_c.is_deleted = True
                        sr = session.get(SourceRecord, old_c.record_id)
                        if sr is not None:
                            sr.is_deleted = True
                        rec_del += 1

                seen_att_ids: set[str] = set()
                for a in issue.get("attachments") or []:
                    aid = str(a["attachment_id"])
                    seen_att_ids.add(aid)
                    cid_assoc = att_to_comment.get(aid)
                    mime = str(a.get("mime_type") or "application/octet-stream").lower()
                    fname_lower = str(a["filename"]).lower()
                    if mime in {"application/octet-stream", "application/vnd.ms-excel"}:
                        if fname_lower.endswith(".md") or fname_lower.endswith(".markdown"):
                            mime = "text/markdown"
                        elif fname_lower.endswith(".csv"):
                            mime = "text/csv"
                        elif fname_lower.endswith(".txt"):
                            mime = "text/plain"
                    dl = dl_map.get(aid)
                    sha_hex = dl.sha256 if dl else a.get("sha256")
                    size_b = dl.size_bytes if dl else int(a.get("size_bytes") or 0)
                    st_path = dl.storage_path if dl else a.get("storage_path")
                    ext_status = (
                        "pending" if mime in SUPPORTED_EXTRACTION_MIMES else "unsupported"
                    )
                    created_at = parse_iso_datetime(a.get("created_at")) or datetime.now(UTC)
                    norm_text = (
                        f"Jira Attachment {aid} on {issue_key}: {a['filename']} ({mime})\n"
                        f"Comment Association: {cid_assoc or 'issue-level'}\n"
                        f"Size: {size_b} bytes | SHA-256: {sha_hex or 'pending'} | "
                        f"Extraction: {ext_status}"
                    )
                    rec = _upsert_jira_subrecord(
                        session,
                        workspace_id=workspace_id,
                        access_scope_key=scope_key,
                        external_id=f"jira-attachment:{issue_key}:{aid}",
                        project_key=project_key,
                        title=f"{issue_key} attachment: {a['filename']}",
                        origin_url=a.get("content_url"),
                        normalized_text=norm_text,
                        raw_payload={
                            "record_subtype": "jira_attachment",
                            "is_synthetic": is_synthetic,
                            "issue_key": issue_key,
                            "comment_id": cid_assoc,
                            "sha256": sha_hex,
                            "extraction_status": ext_status,
                            **a,
                        },
                        event_time=created_at,
                    )
                    row = session.execute(
                        select(JiraAttachment).where(
                            JiraAttachment.workspace_id == workspace_id,
                            JiraAttachment.issue_key == issue_key,
                            JiraAttachment.attachment_id == aid,
                        )
                    ).scalar_one_or_none()
                    if row is None:
                        session.add(
                            JiraAttachment(
                                id=uuid.uuid4(),
                                workspace_id=workspace_id,
                                record_id=rec.id,
                                issue_key=issue_key,
                                attachment_id=aid,
                                comment_id=cid_assoc,
                                filename=str(a["filename"]),
                                mime_type=mime,
                                size_bytes=size_b,
                                sha256=sha_hex,
                                storage_path=st_path,
                                author_name=a.get("author_name"),
                                source_url=a.get("content_url"),
                                extraction_status=ext_status,
                                access_scope_key=scope_key,
                                is_deleted=False,
                                created_at=created_at,
                            )
                        )
                    else:
                        sha_changed = sha_hex != row.sha256
                        row.is_deleted = False
                        row.comment_id = cid_assoc
                        row.sha256 = sha_hex
                        row.size_bytes = size_b
                        row.storage_path = st_path
                        if sha_changed:
                            if row.extracted_record_id is not None:
                                ext_sr = session.get(SourceRecord, row.extracted_record_id)
                                if ext_sr is not None:
                                    ext_sr.is_deleted = True
                            row.extraction_status = ext_status
                        elif row.extraction_status not in {"completed", "unsupported"}:
                            row.extraction_status = ext_status
                    a_cnt += 1

                    if ext_status == "pending":
                        _, created = enqueue_sync_job(
                            session,
                            workspace_id=workspace_id,
                            source_type=None,  # per-attachment idempotency_key handles dedup
                            job_type="extract_attachment",
                            idempotency_key=f"extract:{workspace_id}:{aid}:{sha_hex or 'nosha'}",
                        )
                        if created:
                            job_cnt += 1

                for old_a in (
                    session.execute(
                        select(JiraAttachment).where(
                            JiraAttachment.workspace_id == workspace_id,
                            JiraAttachment.issue_key == issue_key,
                            JiraAttachment.is_deleted.is_(False),
                        )
                    )
                    .scalars()
                    .all()
                ):
                    if old_a.attachment_id not in seen_att_ids:
                        old_a.is_deleted = True
                        sr = session.get(SourceRecord, old_a.record_id)
                        if sr is not None:
                            sr.is_deleted = True
                        if old_a.extracted_record_id is not None:
                            ext_sr = session.get(SourceRecord, old_a.extracted_record_id)
                            if ext_sr is not None:
                                ext_sr.is_deleted = True
                        rec_del += 1

            return JiraCommentsAttachmentsResult(
                comments_upserted=c_cnt,
                attachments_upserted=a_cnt,
                reconciled_deleted=rec_del,
                extraction_jobs_queued=job_cnt,
            )
