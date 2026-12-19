"""Durable PostgreSQL-backed job queue, lease recovery, and sync scheduler."""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.storage.models import IndexJob, SyncStatus
from app.storage.rls import set_rls_context


def compute_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = 5.0,
    max_seconds: float = 300.0,
    jitter_fn: Callable[[], float] | None = None,
) -> float:
    """Compute bounded exponential backoff with deterministic or random jitter."""
    exp_delay = min(max_seconds, base_seconds * (2 ** max(0, attempt - 1)))
    rand_val = jitter_fn() if jitter_fn is not None else random.random()
    jitter = max(0.0, min(1.0, rand_val)) * 0.25 * exp_delay
    return round(min(max_seconds, exp_delay + jitter), 3)


def enqueue_sync_job(
    session: Session,
    *,
    workspace_id: str,
    source_type: str | None = None,
    job_type: str = "sync",
    idempotency_key: str | None = None,
    max_attempts: int = 4,
    now: datetime | None = None,
) -> tuple[IndexJob, bool]:
    """Enqueue a durable job while preventing duplicate or overlapping active jobs."""
    ts = now or datetime.now(UTC)

    if idempotency_key:
        existing = session.execute(
            select(IndexJob)
            .where(
                IndexJob.workspace_id == workspace_id,
                IndexJob.idempotency_key == idempotency_key,
                IndexJob.status.in_(("queued", "running", "retrying", "completed")),
            )
            .order_by(IndexJob.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False

    if source_type is not None:
        overlapping = session.execute(
            select(IndexJob)
            .where(
                IndexJob.workspace_id == workspace_id,
                IndexJob.source_type == source_type,
                IndexJob.job_type == job_type,
                IndexJob.status.in_(("queued", "running", "retrying")),
            )
            .order_by(IndexJob.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if overlapping is not None:
            return overlapping, False

    job = IndexJob(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        job_type=job_type,
        source_type=source_type,
        idempotency_key=idempotency_key,
        status="queued",
        attempt_count=0,
        max_attempts=max_attempts,
        next_run_at=ts,
    )
    session.add(job)
    session.flush()
    return job, True


def claim_next_job(
    session: Session,
    *,
    worker_id: str,
    lease_seconds: int = 120,
    now: datetime | None = None,
) -> IndexJob | None:
    """Atomically claim one due or lease-expired job using FOR UPDATE SKIP LOCKED."""
    ts = now or datetime.now(UTC)
    stmt = (
        select(IndexJob)
        .where(
            IndexJob.cancel_requested.is_(False),
            or_(
                and_(
                    IndexJob.status.in_(("queued", "retrying")),
                    or_(IndexJob.next_run_at.is_(None), IndexJob.next_run_at <= ts),
                ),
                and_(
                    IndexJob.status == "running",
                    IndexJob.lease_expires_at.is_not(None),
                    IndexJob.lease_expires_at < ts,
                ),
            ),
        )
        .order_by(IndexJob.created_at.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    job = session.execute(stmt).scalar_one_or_none()
    if job is None:
        return None

    if job.attempt_count >= job.max_attempts:
        job.status = "failed"
        job.lease_owner = None
        job.lease_expires_at = None
        job.finished_at = ts
        job.error_message = job.error_message or "Max retry attempts exceeded after lease expiry"
        session.flush()
        return None

    job.attempt_count += 1
    job.status = "running"
    job.lease_owner = worker_id
    job.heartbeat_at = ts
    job.lease_expires_at = ts + timedelta(seconds=lease_seconds)
    if job.started_at is None:
        job.started_at = ts
    session.flush()
    return job


def renew_job_lease(
    session: Session,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    attempt_count: int,
    lease_seconds: int = 120,
    processed_items: int | None = None,
    now: datetime | None = None,
) -> bool:
    """Extend lease and heartbeat only if caller still owns the active lease."""
    ts = now or datetime.now(UTC)
    values: dict[str, object] = {
        "heartbeat_at": ts,
        "lease_expires_at": ts + timedelta(seconds=lease_seconds),
    }
    if processed_items is not None:
        values["processed_items"] = processed_items
    res = session.execute(
        update(IndexJob)
        .where(
            IndexJob.id == job_id,
            IndexJob.status == "running",
            IndexJob.lease_owner == worker_id,
            IndexJob.attempt_count == attempt_count,
        )
        .values(**values)
    )
    return res.rowcount == 1


def complete_job(
    session: Session,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    attempt_count: int,
    total_items: int,
    processed_items: int,
    now: datetime | None = None,
) -> bool:
    """Mark job completed only if caller still holds the active fenced lease."""
    ts = now or datetime.now(UTC)
    res = session.execute(
        update(IndexJob)
        .where(
            IndexJob.id == job_id,
            IndexJob.status == "running",
            IndexJob.lease_owner == worker_id,
            IndexJob.attempt_count == attempt_count,
        )
        .values(
            status="completed",
            total_items=total_items,
            processed_items=processed_items,
            error_message=None,
            lease_owner=None,
            lease_expires_at=None,
            finished_at=ts,
        )
    )
    return res.rowcount == 1


def fail_or_retry_job(
    session: Session,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    attempt_count: int,
    error_message: str,
    now: datetime | None = None,
    jitter_fn: Callable[[], float] | None = None,
) -> str | None:
    """Transition job to retrying or terminal failed only if caller still owns lease."""
    ts = now or datetime.now(UTC)
    job = session.execute(
        select(IndexJob)
        .where(
            IndexJob.id == job_id,
            IndexJob.status == "running",
            IndexJob.lease_owner == worker_id,
            IndexJob.attempt_count == attempt_count,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if job is None:
        return None

    safe_err = error_message[:500]
    if job.cancel_requested:
        job.status = "cancelled"
        job.error_message = safe_err
        job.lease_owner = None
        job.lease_expires_at = None
        job.finished_at = ts
        session.flush()
        return "cancelled"

    if job.attempt_count < job.max_attempts:
        delay = compute_backoff_seconds(job.attempt_count, jitter_fn=jitter_fn)
        job.status = "retrying"
        job.error_message = safe_err
        job.next_run_at = ts + timedelta(seconds=delay)
        job.lease_owner = None
        job.lease_expires_at = None
        session.flush()
        return "retrying"

    job.status = "failed"
    job.error_message = safe_err
    job.lease_owner = None
    job.lease_expires_at = None
    job.finished_at = ts
    session.flush()
    return "failed"


def request_job_cancellation(
    session: Session,
    *,
    job_id: uuid.UUID,
    now: datetime | None = None,
) -> bool:
    """Safely cancel a queued/retrying job immediately or flag a running job."""
    ts = now or datetime.now(UTC)
    job = session.get(IndexJob, job_id)
    if job is None or job.status in {"completed", "failed", "cancelled"}:
        return False
    job.cancel_requested = True
    if job.status in {"queued", "retrying"}:
        job.status = "cancelled"
        job.finished_at = ts
    session.flush()
    return True


def ensure_sync_schedules(
    session: Session,
    *,
    workspace_id: str,
    settings: Settings,
    now: datetime | None = None,
) -> list[SyncStatus]:
    """Ensure SyncStatus rows exist with configured intervals and enablement."""
    ts = now or datetime.now(UTC)
    configs = {
        "github": (
            settings.sync_github_enabled,
            settings.sync_github_interval_seconds,
            settings.github_connector_mode,
        ),
        "jira": (
            settings.sync_jira_enabled,
            settings.sync_jira_interval_seconds,
            settings.jira_connector_mode,
        ),
        "teams": (
            settings.sync_teams_enabled,
            settings.sync_teams_interval_seconds,
            settings.teams_connector_mode,
        ),
    }
    rows: list[SyncStatus] = []
    for source_type, (enabled, interval_seconds, mode) in configs.items():
        row = session.execute(
            select(SyncStatus).where(
                SyncStatus.workspace_id == workspace_id,
                SyncStatus.source_type == source_type,
            )
        ).scalar_one_or_none()
        if row is None:
            row = SyncStatus(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                source_type=source_type,
                mode=mode,
                enabled=enabled,
                interval_seconds=interval_seconds,
                next_run_at=ts + timedelta(seconds=interval_seconds) if enabled else None,
            )
            session.add(row)
        else:
            row.enabled = enabled
            row.interval_seconds = interval_seconds
            if not enabled:
                row.next_run_at = None
            elif row.next_run_at is None:
                row.next_run_at = ts + timedelta(seconds=interval_seconds)
        rows.append(row)
    session.flush()
    return rows


def enqueue_due_sync_jobs(
    session: Session,
    *,
    workspace_id: str,
    settings: Settings,
    now: datetime | None = None,
) -> list[IndexJob]:
    """Enqueue sync jobs for enabled sources whose next_run_at is due."""
    ts = now or datetime.now(UTC)
    schedules = ensure_sync_schedules(session, workspace_id=workspace_id, settings=settings, now=ts)
    created_jobs: list[IndexJob] = []
    for sched in schedules:
        if not sched.enabled:
            continue
        if sched.next_run_at is not None and sched.next_run_at > ts:
            continue
        bucket = int(ts.timestamp()) // max(1, sched.interval_seconds)
        idem = f"sched:{workspace_id}:{sched.source_type}:{bucket}"
        job, created = enqueue_sync_job(
            session,
            workspace_id=workspace_id,
            source_type=sched.source_type,
            job_type="sync",
            idempotency_key=idem,
            max_attempts=settings.worker_max_attempts,
            now=ts,
        )
        sched.next_run_at = ts + timedelta(seconds=sched.interval_seconds)
        if created:
            created_jobs.append(job)
    session.flush()
    return created_jobs


def run_worker_once(
    session_factory: sessionmaker,
    *,
    worker_id: str,
    workspace_id: str,
    scope_keys: tuple[str, ...] = ("default",),
    handler: Callable[[IndexJob], tuple[int, int]],
    settings: Settings,
    now_fn: Callable[[], datetime] | None = None,
) -> bool:
    """Claim one job in a short RLS tx, execute outside DB tx, then finalize fenced."""
    get_now = now_fn or (lambda: datetime.now(UTC))

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            job = claim_next_job(
                session,
                worker_id=worker_id,
                lease_seconds=settings.worker_lease_seconds,
                now=get_now(),
            )
            if job is None:
                return False
            job_id = job.id
            attempt_count = job.attempt_count
            job_snapshot = IndexJob(
                id=job.id,
                workspace_id=job.workspace_id,
                job_type=job.job_type,
                source_type=job.source_type,
                idempotency_key=job.idempotency_key,
                status=job.status,
                attempt_count=job.attempt_count,
                max_attempts=job.max_attempts,
            )

    try:
        total_items, processed_items = handler(job_snapshot)
    except Exception as exc:
        with session_factory() as session:
            with session.begin():
                set_rls_context(session, workspace_id, scope_keys)
                fail_or_retry_job(
                    session,
                    job_id=job_id,
                    worker_id=worker_id,
                    attempt_count=attempt_count,
                    error_message=str(exc),
                    now=get_now(),
                )
        return True

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            complete_job(
                session,
                job_id=job_id,
                worker_id=worker_id,
                attempt_count=attempt_count,
                total_items=total_items,
                processed_items=processed_items,
                now=get_now(),
            )
    return True
