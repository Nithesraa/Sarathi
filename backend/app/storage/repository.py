"""Parameterized canonical repository and bounded single-worker job helper."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.storage.ids import deterministic_record_id, deterministic_revision_id, sha256_text
from app.storage.models import (
    AccessScope,
    IndexJob,
    SourceRecord,
    SourceRevision,
    Workspace,
)

MAX_CONCURRENT_JOBS = 1


def list_authorized_workspaces(session: Session, principal_id: uuid.UUID) -> list[Workspace]:
    """Return only workspaces for which the principal has an active non-revoked scope."""
    stmt = (
        select(Workspace)
        .join(AccessScope, AccessScope.workspace_id == Workspace.id)
        .where(
            AccessScope.principal_id == principal_id,
            AccessScope.revoked_at.is_(None),
        )
        .distinct()
        .order_by(Workspace.id)
    )
    return list(session.execute(stmt).scalars().all())


def upsert_source_record_revision(
    session: Session,
    *,
    workspace_id: str,
    source_type: str,
    external_id: str,
    project_key: str,
    title: str,
    access_scope_key: str,
    version_hash: str,
    raw_payload: dict,
    normalized_text: str,
    origin_url: str | None = None,
    event_time: datetime | None = None,
) -> tuple[SourceRecord, SourceRevision, bool]:
    """Idempotently upsert a source record and create an immutable active revision if changed.

    Returns (record, revision, created_new_revision).
    """
    record_id = deterministic_record_id(workspace_id, source_type, external_id)
    revision_id = deterministic_revision_id(record_id, version_hash)
    content_hash = sha256_text(normalized_text)

    record = session.get(SourceRecord, record_id)
    if record is None:
        record = SourceRecord(
            id=record_id,
            workspace_id=workspace_id,
            source_type=source_type,
            external_id=external_id,
            project_key=project_key,
            title=title,
            origin_url=origin_url,
            access_scope_key=access_scope_key,
            current_revision_id=revision_id,
            is_deleted=False,
        )
        session.add(record)
        session.flush()
    else:
        record.title = title
        record.origin_url = origin_url
        record.project_key = project_key
        record.access_scope_key = access_scope_key
        record.is_deleted = False
        record.deleted_at = None

    existing_rev = session.get(SourceRevision, revision_id)
    if existing_rev is not None:
        if record.current_revision_id != existing_rev.id:
            session.execute(
                update(SourceRevision)
                .where(
                    SourceRevision.record_id == record.id,
                    SourceRevision.id != existing_rev.id,
                    SourceRevision.is_active.is_(True),
                )
                .values(is_active=False)
            )
            existing_rev.is_active = True
            record.current_revision_id = existing_rev.id
        session.flush()
        return record, existing_rev, False

    max_rev = (
        session.execute(
            select(SourceRevision.revision_number)
            .where(SourceRevision.record_id == record.id)
            .order_by(SourceRevision.revision_number.desc())
            .limit(1)
        ).scalar_one_or_none()
        or 0
    )

    session.execute(
        update(SourceRevision)
        .where(SourceRevision.record_id == record.id, SourceRevision.is_active.is_(True))
        .values(is_active=False)
    )

    new_rev = SourceRevision(
        id=revision_id,
        workspace_id=workspace_id,
        record_id=record.id,
        revision_number=max_rev + 1,
        version_hash=version_hash,
        content_hash=content_hash,
        raw_payload=raw_payload,
        normalized_text=normalized_text,
        event_time=event_time,
        is_active=True,
        is_tombstone=False,
    )
    session.add(new_rev)
    record.current_revision_id = new_rev.id
    session.flush()
    return record, new_rev, True


def tombstone_source_record(
    session: Session,
    *,
    workspace_id: str,
    record_id: uuid.UUID,
) -> SourceRecord | None:
    """Mark a source record deleted and append a tombstone revision."""
    record = session.execute(
        select(SourceRecord).where(
            SourceRecord.id == record_id,
            SourceRecord.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if record is None:
        return None

    now = datetime.now(UTC)
    record.is_deleted = True
    record.deleted_at = now

    session.execute(
        update(SourceRevision)
        .where(SourceRevision.record_id == record.id, SourceRevision.is_active.is_(True))
        .values(is_active=False)
    )

    tombstone_hash = sha256_text(f"tombstone:{record.id}:{now.isoformat()}")
    tombstone_id = deterministic_revision_id(record.id, tombstone_hash)
    max_rev = (
        session.execute(
            select(SourceRevision.revision_number)
            .where(SourceRevision.record_id == record.id)
            .order_by(SourceRevision.revision_number.desc())
            .limit(1)
        ).scalar_one_or_none()
        or 0
    )
    tomb_rev = SourceRevision(
        id=tombstone_id,
        workspace_id=workspace_id,
        record_id=record.id,
        revision_number=max_rev + 1,
        version_hash=tombstone_hash,
        content_hash=sha256_text(""),
        raw_payload={"tombstone": True},
        normalized_text="",
        is_active=True,
        is_tombstone=True,
    )
    session.add(tomb_rev)
    record.current_revision_id = tomb_rev.id
    session.flush()
    return record


def get_authorized_evidence(
    session: Session,
    *,
    workspace_id: str,
    allowed_scopes: tuple[str, ...],
    record_id: uuid.UUID,
) -> tuple[SourceRecord, SourceRevision] | None:
    """Fetch active, non-deleted, non-tombstone evidence scoped to authorized workspace+scopes."""
    stmt = (
        select(SourceRecord, SourceRevision)
        .join(SourceRevision, SourceRevision.id == SourceRecord.current_revision_id)
        .where(
            SourceRecord.id == record_id,
            SourceRecord.workspace_id == workspace_id,
            SourceRecord.access_scope_key.in_(allowed_scopes),
            SourceRecord.is_deleted.is_(False),
            SourceRevision.is_active.is_(True),
            SourceRevision.is_tombstone.is_(False),
        )
    )
    row = session.execute(stmt).first()
    if row is None:
        return None
    return row[0], row[1]


def enqueue_bounded_job(
    session: Session,
    *,
    workspace_id: str,
    job_type: str,
    total_items: int = 0,
) -> IndexJob:
    """Create an IndexJob while enforcing MAX_CONCURRENT_JOBS=1."""
    running_count = (
        session.execute(
            select(IndexJob).where(
                IndexJob.workspace_id == workspace_id,
                IndexJob.status == "running",
            )
        )
        .scalars()
        .all()
    )
    if len(running_count) >= MAX_CONCURRENT_JOBS:
        raise RuntimeError("A model/index job is already running for this workspace")

    job = IndexJob(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        job_type=job_type,
        status="queued",
        total_items=total_items,
        processed_items=0,
    )
    session.add(job)
    session.flush()
    return job
