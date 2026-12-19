"""Transactional source-aware chunking persistence and metrics."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.chunking.common import CHUNKING_VERSION, ChunkCandidate
from app.chunking.github_activity_chunker import (
    GITHUB_ACTIVITY_SUBTYPES,
    chunk_github_activity,
)
from app.chunking.github_chunker import chunk_github_markdown
from app.chunking.jira_chunker import chunk_jira_issue, chunk_jira_subrecord
from app.chunking.teams_chunker import chunk_teams_conversation
from app.chunking.token_budget import DualTokenizerBudgeter
from app.storage.models import Chunk, SourceRecord, SourceRevision, Workspace
from app.storage.rls import set_rls_context


@dataclass
class SourceChunkStats:
    """Per-source chunking metrics."""

    records_processed: int = 0
    parents_created: int = 0
    children_created: int = 0
    duplicates_skipped: int = 0
    oversized_count: int = 0
    techniques: set[str] = field(default_factory=set)
    child_token_counts: list[int] = field(default_factory=list)

    @property
    def min_tokens(self) -> int:
        return min(self.child_token_counts) if self.child_token_counts else 0

    @property
    def max_tokens(self) -> int:
        return max(self.child_token_counts) if self.child_token_counts else 0

    @property
    def avg_tokens(self) -> float:
        if not self.child_token_counts:
            return 0.0
        return round(sum(self.child_token_counts) / len(self.child_token_counts), 2)


@dataclass
class WorkspaceChunkOutcome:
    """Overall chunking run outcome."""

    workspace_id: str
    elapsed_ms: float
    by_source: dict[str, SourceChunkStats]


def _chunk_record(
    *,
    record: SourceRecord,
    revision: SourceRevision,
    is_synthetic: bool,
    budgeter: DualTokenizerBudgeter,
    teams_gap_minutes: int,
) -> list[ChunkCandidate]:
    if record.source_type == "github":
        subtype = str((revision.raw_payload or {}).get("record_subtype") or "")
        if subtype in GITHUB_ACTIVITY_SUBTYPES:
            return chunk_github_activity(
                workspace_id=record.workspace_id,
                project_key=record.project_key,
                record_id=record.id,
                revision_id=revision.id,
                access_scope_key=record.access_scope_key,
                raw_payload=revision.raw_payload,
                normalized_text=revision.normalized_text,
                budgeter=budgeter,
                is_synthetic=is_synthetic,
                event_time=revision.event_time,
            )
        return chunk_github_markdown(
            workspace_id=record.workspace_id,
            project_key=record.project_key,
            record_id=record.id,
            revision_id=revision.id,
            access_scope_key=record.access_scope_key,
            raw_payload=revision.raw_payload,
            normalized_text=revision.normalized_text,
            budgeter=budgeter,
            is_synthetic=is_synthetic,
            event_time=revision.event_time,
        )
    if record.source_type == "teams":
        return chunk_teams_conversation(
            workspace_id=record.workspace_id,
            project_key=record.project_key,
            record_id=record.id,
            revision_id=revision.id,
            access_scope_key=record.access_scope_key,
            raw_payload=revision.raw_payload,
            normalized_text=revision.normalized_text,
            budgeter=budgeter,
            gap_minutes=teams_gap_minutes,
            is_synthetic=is_synthetic,
            event_time=revision.event_time,
        )
    if record.source_type == "jira":
        subtype = str((revision.raw_payload or {}).get("record_subtype") or "")
        if subtype in {"jira_comment", "jira_attachment_extracted"}:
            return chunk_jira_subrecord(
                workspace_id=record.workspace_id,
                project_key=record.project_key,
                record_id=record.id,
                revision_id=revision.id,
                access_scope_key=record.access_scope_key,
                raw_payload=revision.raw_payload,
                normalized_text=revision.normalized_text,
                budgeter=budgeter,
                is_synthetic=is_synthetic,
                event_time=revision.event_time,
            )
        return chunk_jira_issue(
            workspace_id=record.workspace_id,
            project_key=record.project_key,
            record_id=record.id,
            revision_id=revision.id,
            access_scope_key=record.access_scope_key,
            raw_payload=revision.raw_payload,
            normalized_text=revision.normalized_text,
            budgeter=budgeter,
            is_synthetic=is_synthetic,
            event_time=revision.event_time,
        )
    raise ValueError(f"Unsupported source_type for chunking: {record.source_type}")


def chunk_workspace_records(
    session_factory: sessionmaker[Session],
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    budgeter: DualTokenizerBudgeter,
    teams_gap_minutes: int = 30,
) -> WorkspaceChunkOutcome:
    """Generate and persist chunks for all active revisions in a workspace under RLS."""
    t0 = time.perf_counter()
    by_source: dict[str, SourceChunkStats] = {
        "github": SourceChunkStats(),
        "teams": SourceChunkStats(),
        "jira": SourceChunkStats(),
    }

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            ws = session.get(Workspace, workspace_id)
            ws_is_synthetic = bool(ws.is_synthetic) if ws else False

            # 1. Deactivate chunks whose records are deleted or whose revision is no longer active
            deleted_rec_ids = (
                session.execute(
                    select(SourceRecord.id).where(
                        SourceRecord.workspace_id == workspace_id,
                        SourceRecord.is_deleted.is_(True),
                    )
                )
                .scalars()
                .all()
            )
            if deleted_rec_ids:
                session.execute(
                    update(Chunk)
                    .where(
                        Chunk.record_id.in_(deleted_rec_ids),
                        Chunk.is_active.is_(True),
                    )
                    .values(is_active=False)
                )

            # 2. Fetch active, non-deleted, non-tombstone records and their current revision
            rows = session.execute(
                select(SourceRecord, SourceRevision)
                .join(SourceRevision, SourceRevision.id == SourceRecord.current_revision_id)
                .where(
                    SourceRecord.workspace_id == workspace_id,
                    SourceRecord.access_scope_key.in_(scope_keys),
                    SourceRecord.is_deleted.is_(False),
                    SourceRevision.is_active.is_(True),
                    SourceRevision.is_tombstone.is_(False),
                )
                .order_by(SourceRecord.source_type, SourceRecord.external_id)
            ).all()

            for record, revision in rows:
                stats = by_source.setdefault(record.source_type, SourceChunkStats())
                stats.records_processed += 1

                # Deactivate any stale-revision chunks for this record
                session.execute(
                    update(Chunk)
                    .where(
                        Chunk.record_id == record.id,
                        Chunk.revision_id != revision.id,
                        Chunk.is_active.is_(True),
                    )
                    .values(is_active=False)
                )

                # Reactivate chunks if this exact revision was previously tombstoned and restored
                session.execute(
                    update(Chunk)
                    .where(
                        Chunk.record_id == record.id,
                        Chunk.revision_id == revision.id,
                        Chunk.chunking_version == CHUNKING_VERSION,
                        Chunk.is_active.is_(False),
                    )
                    .values(is_active=True)
                )

                existing_for_rev = (
                    session.execute(
                        select(Chunk.id).where(
                            Chunk.record_id == record.id,
                            Chunk.revision_id == revision.id,
                            Chunk.chunking_version == CHUNKING_VERSION,
                            Chunk.is_active.is_(True),
                        )
                    )
                    .scalars()
                    .all()
                )
                if existing_for_rev:
                    stats.duplicates_skipped += len(existing_for_rev)
                    continue

                rec_is_synthetic = bool(
                    ws_is_synthetic and revision.raw_payload.get("is_synthetic", False)
                )
                candidates = _chunk_record(
                    record=record,
                    revision=revision,
                    is_synthetic=rec_is_synthetic,
                    budgeter=budgeter,
                    teams_gap_minutes=teams_gap_minutes,
                )

                for cand in candidates:
                    if not cand.is_parent and not budgeter.fits_limits(cand.embedding_text):
                        stats.oversized_count += 1
                    locator = {
                        **cand.source_locator,
                        "technique": cand.technique,
                        "is_synthetic": cand.is_synthetic,
                    }
                    session.add(
                        Chunk(
                            id=cand.id,
                            workspace_id=cand.workspace_id,
                            record_id=cand.record_id,
                            revision_id=cand.revision_id,
                            parent_chunk_id=cand.parent_chunk_id,
                            source_type=cand.source_type,
                            chunk_type=cand.chunk_type,
                            chunk_index=cand.chunk_index,
                            raw_text=cand.raw_text,
                            embedding_text=cand.embedding_text,
                            token_count=cand.token_count,
                            source_locator=locator,
                            entity_keys=list(cand.entity_keys),
                            access_scope_key=cand.access_scope_key,
                            content_hash=cand.content_hash,
                            chunking_version=cand.chunking_version,
                            index_state="pending",
                            is_active=True,
                            is_parent=cand.is_parent,
                            event_time=cand.event_time,
                        )
                    )
                    stats.techniques.add(cand.technique)
                    if cand.is_parent:
                        stats.parents_created += 1
                    else:
                        stats.children_created += 1
                        stats.child_token_counts.append(cand.token_count)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return WorkspaceChunkOutcome(
        workspace_id=workspace_id,
        elapsed_ms=elapsed_ms,
        by_source=by_source,
    )


def list_authorized_chunks(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    source_type: str | None = None,
    chunk_type: str | None = None,
    issue_key: str | None = None,
    project_key: str | None = None,
    include_parents: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> tuple[int, list[Chunk]]:
    """Paginated, RLS-scoped chunk listing for Chunk Explorer."""
    filters: list[Any] = [
        Chunk.workspace_id == workspace_id,
        Chunk.access_scope_key.in_(scope_keys),
        Chunk.is_active.is_(True),
    ]
    if source_type:
        filters.append(Chunk.source_type == source_type)
    if chunk_type:
        filters.append(Chunk.chunk_type == chunk_type)
    if issue_key and issue_key.strip():
        filters.append(Chunk.entity_keys.contains([issue_key.strip().upper()]))
    if not include_parents:
        filters.append(Chunk.is_parent.is_(False))

    base_stmt = select(Chunk)
    id_stmt = select(Chunk.id)
    if project_key and project_key.strip():
        proj = project_key.strip().upper()
        base_stmt = base_stmt.join(SourceRecord, SourceRecord.id == Chunk.record_id)
        id_stmt = id_stmt.join(SourceRecord, SourceRecord.id == Chunk.record_id)
        filters.append(SourceRecord.project_key == proj)

    all_ids = session.execute(id_stmt.where(*filters)).scalars().all()
    total = len(all_ids)
    rows = (
        session.execute(
            base_stmt.where(*filters)
            .order_by(Chunk.source_type, Chunk.record_id, Chunk.chunk_index)
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return total, list(rows)


def get_authorized_parent_chunk(
    session: Session,
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    parent_id: uuid.UUID,
) -> Chunk | None:
    """Fetch an authorized active parent chunk."""
    return session.execute(
        select(Chunk).where(
            Chunk.id == parent_id,
            Chunk.workspace_id == workspace_id,
            Chunk.access_scope_key.in_(scope_keys),
            Chunk.is_active.is_(True),
        )
    ).scalar_one_or_none()
