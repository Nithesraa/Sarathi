"""Module 02 & 03 API routes: demo session, workspaces, sources, ingestions, jobs, evidence."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.service import (
    authorize_workspace_access,
    ensure_demo_seed_data,
    issue_demo_token,
    resolve_principal_from_header,
)
from app.auth.teams_service import (
    check_and_record_teams_activity,
    is_approved_synthetic_question,
    resolve_teams_pilot_identity,
    verify_service_request,
)
from app.chunking.service import list_authorized_chunks
from app.config import Settings, get_settings
from app.connectors.base import ConnectorError
from app.connectors.ingestion import (
    build_builtin_fixture_scope,
    build_live_github_synthetic_scope,
    build_live_jira_synthetic_scope,
    build_live_teams_graph_scope,
    run_connector_ingestion,
)
from app.delivery.episodes import build_workspace_episodes, list_authorized_episodes
from app.embeddings.provider import BgeSmallOnnxProvider
from app.generation.orchestrator import QueryJobManager, execute_rag_query
from app.generation.providers import build_llm_provider
from app.generation.schemas import QueryResponseOut
from app.generation.validator import recheck_packet_freshness_and_auth
from app.jobs.queue import ensure_sync_schedules
from app.retrieval.reranker import MiniLmOnnxReranker
from app.storage.models import (
    Chunk,
    DeliveryEpisode,
    GitHubCommit,
    GitHubDeployment,
    GitHubPullRequest,
    IndexJob,
    JiraAttachment,
    JiraComment,
    Principal,
    SecurityAuditEvent,
    SharedConversationAudience,
    SourceRecord,
    SyncStatus,
    Workspace,
)
from app.storage.repository import get_authorized_evidence, list_authorized_workspaces
from app.storage.rls import set_rls_context

router = APIRouter(prefix="/api/v1", tags=["v1"])


class DemoSessionRequest(BaseModel):
    """Request to start a local synthetic demo session."""

    username: str = Field(..., min_length=1, max_length=64)


class WorkspaceOut(BaseModel):
    """Authorized workspace summary."""

    id: str
    name: str
    is_synthetic: bool


class DemoSessionResponse(BaseModel):
    """Signed demo session token and authorized workspaces."""

    token: str
    username: str
    workspaces: list[WorkspaceOut]


class EvidenceOut(BaseModel):
    """Authorized source record and active revision excerpt."""

    record_id: uuid.UUID
    revision_id: uuid.UUID
    workspace_id: str
    source_type: str
    external_id: str
    project_key: str
    title: str
    origin_url: str | None
    normalized_text: str
    content_hash: str
    revision_number: int
    event_time: datetime | None = None
    ingested_at: datetime | None = None
    author: str | None = None
    source_locator: dict = Field(default_factory=dict)
    is_synthetic: bool = True


class OverviewOut(BaseModel):
    """Authorized workspace overview counts, runtime config, and recent jobs."""

    workspace_id: str
    is_synthetic: bool
    source_counts: dict[str, int]
    chunk_counts: dict[str, int]
    episode_count: int
    runtime_config: dict[str, str | int | bool]
    recent_jobs: list[JobOut]


class SourceStatusOut(BaseModel):
    """Source connector status for an authorized workspace."""

    source_type: str
    mode: str
    record_count: int
    last_success_at: datetime | None
    last_error: str | None
    enabled: bool = True
    interval_seconds: int = 900
    next_run_at: datetime | None = None


class IngestionRequest(BaseModel):
    """Request to run fixture ingestion for one or all allowed sources."""

    workspace_id: str = Field(..., min_length=1, max_length=64)
    source_types: list[Literal["github", "teams", "jira"]] = Field(
        default_factory=lambda: ["github", "teams", "jira"]
    )


class IngestionJobSummary(BaseModel):
    """Summary of one completed or failed ingestion job."""

    job_id: uuid.UUID
    source_type: str
    mode: str
    is_synthetic: bool
    status: str
    total_records: int
    new_revisions: int
    tombstoned_records: int


class IngestionResponse(BaseModel):
    """Response returned by POST /api/v1/ingestions (202)."""

    workspace_id: str
    jobs: list[IngestionJobSummary]


class JobOut(BaseModel):
    """Persisted IndexJob status."""

    job_id: uuid.UUID
    workspace_id: str
    job_type: str
    source_type: str | None = None
    status: str
    attempt_count: int = 0
    max_attempts: int = 4
    total_items: int
    processed_items: int
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None


class ChunkOut(BaseModel):
    """Chunk preview item for Chunk Explorer."""

    chunk_id: uuid.UUID
    parent_chunk_id: uuid.UUID | None
    record_id: uuid.UUID
    revision_id: uuid.UUID
    workspace_id: str
    source_type: str
    chunk_type: str
    chunk_index: int
    raw_text: str
    embedding_text: str
    token_count: int
    source_locator: dict
    entity_keys: list[str]
    chunking_version: str
    index_state: str
    is_parent: bool


class ChunkListOut(BaseModel):
    """Paginated Chunk Explorer response."""

    workspace_id: str
    total: int
    limit: int
    offset: int
    items: list[ChunkOut]


class EpisodeOut(BaseModel):
    """Authorized delivery episode response."""

    episode_id: uuid.UUID
    workspace_id: str
    project_key: str
    issue_key: str
    title: str
    status: str
    owner: str
    due_date: datetime | None
    verification_state: str
    is_synthetic: bool
    as_of: datetime | None
    recomputed_at: datetime
    summary: dict
    evidence: list[dict]


class QueryRequest(BaseModel):
    """Grounded RAG query request."""

    workspace_id: str = Field(..., min_length=1, max_length=64)
    question: str = Field(..., min_length=1, max_length=500)
    source_types: list[Literal["github", "teams", "jira"]] | None = None
    include_debug: bool = False
    async_mode: bool = False


class QueryPollOut(BaseModel):
    """Async query poll response (either in-progress stage or completed validated result)."""

    query_id: str
    stage: str
    completed: bool
    result: QueryResponseOut | None = None


class TeamsQueryRequest(BaseModel):
    """Signed service-to-service Teams query request."""

    question: str = Field(..., min_length=1, max_length=500)
    workspace_id: str | None = Field(default=None, max_length=64)
    source_types: list[Literal["github", "teams", "jira"]] | None = None
    async_mode: bool = True


def _get_session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory


@router.post("/demo/session", response_model=DemoSessionResponse)
def create_demo_session(
    body: DemoSessionRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> DemoSessionResponse:
    """Authenticate a deterministic synthetic demo principal."""
    if settings.auth_mode != "demo":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Demo authentication is disabled in enterprise mode",
        )
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ensure_demo_seed_data(session)
            principal = session.execute(
                select(Principal).where(
                    Principal.username == body.username,
                    Principal.is_demo.is_(True),
                )
            ).scalar_one_or_none()
            if principal is None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Unknown demo principal",
                )
            workspaces = list_authorized_workspaces(session, principal.id)
            token = issue_demo_token(
                principal.username,
                settings.demo_session_secret.get_secret_value(),
            )
            return DemoSessionResponse(
                token=token,
                username=principal.username,
                workspaces=[
                    WorkspaceOut(id=w.id, name=w.name, is_synthetic=w.is_synthetic)
                    for w in workspaces
                ],
            )


@router.get("/workspaces", response_model=list[WorkspaceOut])
def get_workspaces(
    request: Request,
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> list[WorkspaceOut]:
    """List only workspaces permitted for the authenticated principal."""
    principal_id, _ = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        workspaces = list_authorized_workspaces(session, principal_id)
        return [
            WorkspaceOut(id=w.id, name=w.name, is_synthetic=w.is_synthetic)
            for w in workspaces
        ]


@router.get("/sources", response_model=list[SourceStatusOut])
def get_sources(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    workspace_id: str = Query(..., min_length=1, max_length=64),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> list[SourceStatusOut]:
    """Return authorized source sync status, counts, and honest live_unverified labels."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            rows = ensure_sync_schedules(
                session, workspace_id=ctx.workspace_id, settings=settings
            )
            by_source = {r.source_type: r for r in rows}

    default_mode = "live_unverified" if settings.allow_live_connectors else "fixture"
    out: list[SourceStatusOut] = []
    for src in ("github", "teams", "jira"):
        row = by_source.get(src)
        out.append(
            SourceStatusOut(
                source_type=src,
                mode=row.mode if row else default_mode,
                record_count=row.record_count if row else 0,
                last_success_at=row.last_success_at if row else None,
                last_error=row.last_error if row else None,
                enabled=row.enabled if row else (src != "teams"),
                interval_seconds=row.interval_seconds if row else 900,
                next_run_at=row.next_run_at if row else None,
            )
        )
    return out


@router.post(
    "/ingestions",
    response_model=IngestionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_ingestion(
    body: IngestionRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> IngestionResponse:
    """Run authorized fixture ingestion for the requested workspace and sources."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, body.workspace_id)

    for src in body.source_types:
        if src not in ctx.allowed_sources:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Source '{src}' is not permitted for this principal",
            )

    jobs: list[IngestionJobSummary] = []
    for src in body.source_types:
        try:
            if (
                src == "jira"
                and ctx.workspace_id == "demo-payment"
                and settings.jira_connector_mode == "live_synthetic"
            ):
                connector, scope = build_live_jira_synthetic_scope(settings, ctx.workspace_id)
            elif (
                src == "github"
                and ctx.workspace_id == "demo-payment"
                and settings.github_connector_mode == "live_synthetic"
            ):
                connector, scope = build_live_github_synthetic_scope(settings, ctx.workspace_id)
            elif (
                src == "teams"
                and ctx.workspace_id == "demo-payment"
                and settings.teams_connector_mode == "live"
            ):
                connector, scope = build_live_teams_graph_scope(settings, ctx.workspace_id)
            else:
                connector, scope = build_builtin_fixture_scope(ctx.workspace_id, src)
            outcome = run_connector_ingestion(
                session_factory,
                workspace_id=ctx.workspace_id,
                scope_keys=ctx.scope_keys,
                connector=connector,
                scope=scope,
            )
        except ConnectorError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Ingestion failed for {src}: {exc}",
            ) from exc

        jobs.append(
            IngestionJobSummary(
                job_id=outcome.job_id,
                source_type=outcome.source_type,
                mode=outcome.mode,
                is_synthetic=outcome.is_synthetic,
                status=outcome.status,
                total_records=outcome.total_records,
                new_revisions=outcome.new_revisions,
                tombstoned_records=outcome.tombstoned_records,
            )
        )

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, ctx.workspace_id, ctx.scope_keys)
            build_workspace_episodes(
                session,
                workspace_id=ctx.workspace_id,
                scope_keys=ctx.scope_keys,
            )

    return IngestionResponse(workspace_id=ctx.workspace_id, jobs=jobs)


@router.get("/overview", response_model=OverviewOut)
def get_overview(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    workspace_id: str = Query(..., min_length=1, max_length=64),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> OverviewOut:
    """Return authorized workspace counts, non-secret runtime config, and recent jobs."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            ws = session.execute(
                select(Workspace).where(Workspace.id == ctx.workspace_id)
            ).scalar_one()

            rec_rows = session.execute(
                select(SourceRecord.source_type, func.count(SourceRecord.id))
                .where(
                    SourceRecord.workspace_id == ctx.workspace_id,
                    SourceRecord.access_scope_key.in_(ctx.scope_keys),
                    SourceRecord.is_deleted.is_(False),
                )
                .group_by(SourceRecord.source_type)
            ).all()
            src_counts = {str(r[0]): int(r[1]) for r in rec_rows}

            teams_msg_count = int(
                session.execute(
                    select(func.count(Chunk.id)).where(
                        Chunk.workspace_id == ctx.workspace_id,
                        Chunk.access_scope_key.in_(ctx.scope_keys),
                        Chunk.is_active.is_(True),
                        Chunk.is_parent.is_(False),
                        Chunk.source_type == "teams",
                    )
                ).scalar_one()
                or 0
            )

            chunk_rows = session.execute(
                select(Chunk.index_state, func.count(Chunk.id))
                .where(
                    Chunk.workspace_id == ctx.workspace_id,
                    Chunk.access_scope_key.in_(ctx.scope_keys),
                    Chunk.is_active.is_(True),
                    Chunk.is_parent.is_(False),
                )
                .group_by(Chunk.index_state)
            ).all()
            state_map = {str(r[0]): int(r[1]) for r in chunk_rows}
            total_chunks = sum(state_map.values())

            episode_count = int(
                session.execute(
                    select(func.count(DeliveryEpisode.id)).where(
                        DeliveryEpisode.workspace_id == ctx.workspace_id
                    )
                ).scalar_one()
                or 0
            )

            job_rows = (
                session.execute(
                    select(IndexJob)
                    .where(IndexJob.workspace_id == ctx.workspace_id)
                    .order_by(IndexJob.started_at.desc().nullslast())
                    .limit(10)
                )
                .scalars()
                .all()
            )

            return OverviewOut(
                workspace_id=ctx.workspace_id,
                is_synthetic=ws.is_synthetic,
                source_counts={
                    "github": src_counts.get("github", 0),
                    "teams_conversations": src_counts.get("teams", 0),
                    "teams_messages": teams_msg_count,
                    "jira": src_counts.get("jira", 0),
                    "github_commits": int(
                        session.execute(
                            select(func.count(GitHubCommit.id)).where(
                                GitHubCommit.workspace_id == ctx.workspace_id,
                                GitHubCommit.access_scope_key.in_(ctx.scope_keys),
                            )
                        ).scalar_one()
                        or 0
                    ),
                    "github_prs": int(
                        session.execute(
                            select(func.count(GitHubPullRequest.id)).where(
                                GitHubPullRequest.workspace_id == ctx.workspace_id,
                                GitHubPullRequest.access_scope_key.in_(ctx.scope_keys),
                            )
                        ).scalar_one()
                        or 0
                    ),
                    "github_deployments": int(
                        session.execute(
                            select(func.count(GitHubDeployment.id)).where(
                                GitHubDeployment.workspace_id == ctx.workspace_id,
                                GitHubDeployment.access_scope_key.in_(ctx.scope_keys),
                            )
                        ).scalar_one()
                        or 0
                    ),
                    "jira_comments": int(
                        session.execute(
                            select(func.count(JiraComment.id)).where(
                                JiraComment.workspace_id == ctx.workspace_id,
                                JiraComment.access_scope_key.in_(ctx.scope_keys),
                                JiraComment.is_deleted.is_(False),
                            )
                        ).scalar_one()
                        or 0
                    ),
                    "jira_attachments": int(
                        session.execute(
                            select(func.count(JiraAttachment.id)).where(
                                JiraAttachment.workspace_id == ctx.workspace_id,
                                JiraAttachment.access_scope_key.in_(ctx.scope_keys),
                                JiraAttachment.is_deleted.is_(False),
                            )
                        ).scalar_one()
                        or 0
                    ),
                    "jira_attachments_completed": int(
                        session.execute(
                            select(func.count(JiraAttachment.id)).where(
                                JiraAttachment.workspace_id == ctx.workspace_id,
                                JiraAttachment.access_scope_key.in_(ctx.scope_keys),
                                JiraAttachment.is_deleted.is_(False),
                                JiraAttachment.extraction_status == "completed",
                            )
                        ).scalar_one()
                        or 0
                    ),
                    "jira_attachments_failed": int(
                        session.execute(
                            select(func.count(JiraAttachment.id)).where(
                                JiraAttachment.workspace_id == ctx.workspace_id,
                                JiraAttachment.access_scope_key.in_(ctx.scope_keys),
                                JiraAttachment.is_deleted.is_(False),
                                JiraAttachment.extraction_status == "failed",
                            )
                        ).scalar_one()
                        or 0
                    ),
                },
                chunk_counts={
                    "total": total_chunks,
                    "ready": state_map.get("ready", 0),
                    "pending": state_map.get("pending", 0),
                    "failed": state_map.get("failed", 0),
                },
                episode_count=episode_count,
                runtime_config={
                    "app_mode": settings.app_mode,
                    "hardware_profile": settings.hardware_profile,
                    "dense_model": settings.dense_model,
                    "dense_dimension": settings.dense_dimension,
                    "reranker_model": settings.reranker_model,
                    "reranker_enabled": settings.reranker_enabled,
                    "reranker_max_length": settings.reranker_max_length,
                    "dense_top_k": settings.dense_top_k,
                    "lexical_top_k": settings.lexical_top_k,
                    "rerank_top_n": settings.rerank_top_n,
                    "evidence_top_k": settings.evidence_top_k,
                    "llm_provider": settings.llm_provider,
                    "llm_model": settings.llm_model,
                },
                recent_jobs=[
                    JobOut(
                        job_id=j.id,
                        workspace_id=j.workspace_id,
                        job_type=j.job_type,
                        status=j.status,
                        total_items=j.total_items,
                        processed_items=j.processed_items,
                        error_message=j.error_message,
                        started_at=j.started_at,
                        finished_at=j.finished_at,
                    )
                    for j in job_rows
                ],
            )


@router.get("/chunks", response_model=ChunkListOut)
def get_chunks(
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=64),
    source_type: Literal["github", "teams", "jira"] | None = Query(default=None),
    chunk_type: str | None = Query(default=None, max_length=32),
    issue_key: str | None = Query(default=None, max_length=32),
    project_key: str | None = Query(default=None, max_length=32),
    include_parents: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> ChunkListOut:
    """Paginated, RLS-scoped chunk preview endpoint for Chunk Explorer."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            total, rows = list_authorized_chunks(
                session,
                workspace_id=ctx.workspace_id,
                scope_keys=ctx.scope_keys,
                source_type=source_type,
                chunk_type=chunk_type,
                issue_key=issue_key,
                project_key=project_key,
                include_parents=include_parents,
                limit=limit,
                offset=offset,
            )
            return ChunkListOut(
                workspace_id=ctx.workspace_id,
                total=total,
                limit=limit,
                offset=offset,
                items=[
                    ChunkOut(
                        chunk_id=c.id,
                        parent_chunk_id=c.parent_chunk_id,
                        record_id=c.record_id,
                        revision_id=c.revision_id,
                        workspace_id=c.workspace_id,
                        source_type=c.source_type,
                        chunk_type=c.chunk_type,
                        chunk_index=c.chunk_index,
                        raw_text=c.raw_text,
                        embedding_text=c.embedding_text,
                        token_count=c.token_count,
                        source_locator=c.source_locator,
                        entity_keys=list(c.entity_keys),
                        chunking_version=c.chunking_version,
                        index_state=c.index_state,
                        is_parent=c.is_parent,
                    )
                    for c in rows
                ],
            )


@router.get("/episodes", response_model=list[EpisodeOut])
def get_episodes(
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=64),
    issue_key: str | None = Query(default=None, max_length=32),
    project_key: str | None = Query(default=None, max_length=32),
    source_type: Literal["github", "teams", "jira"] | None = Query(default=None),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> list[EpisodeOut]:
    """Return authorized delivery episodes with per-evidence authorization recheck."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            views = list_authorized_episodes(
                session,
                workspace_id=ctx.workspace_id,
                scope_keys=ctx.scope_keys,
                issue_key=issue_key,
                project_key=project_key,
                source_type=source_type,
            )
            return [
                EpisodeOut(
                    episode_id=v.episode_id,
                    workspace_id=v.workspace_id,
                    project_key=v.project_key,
                    issue_key=v.issue_key,
                    title=v.title,
                    status=v.status,
                    owner=v.owner,
                    due_date=v.due_date,
                    verification_state=v.verification_state,
                    is_synthetic=v.is_synthetic,
                    as_of=v.as_of,
                    recomputed_at=v.recomputed_at,
                    summary=v.summary,
                    evidence=v.evidence,
                )
                for v in views
            ]


def _get_runtime_providers(request: Request, settings: Settings) -> tuple:
    if request.app.state.embedding_provider is None:
        request.app.state.embedding_provider = BgeSmallOnnxProvider(
            model_id=settings.dense_model,
            dimension=settings.dense_dimension,
        )
    if request.app.state.reranker is None and settings.reranker_enabled:
        request.app.state.reranker = MiniLmOnnxReranker(
            model_id=settings.reranker_model,
            max_length=settings.reranker_max_length,
            query_budget=settings.rerank_query_token_budget,
        )
    if request.app.state.llm_provider is None:
        request.app.state.llm_provider = build_llm_provider(settings)
    return (
        request.app.state.embedding_provider,
        request.app.state.reranker if settings.reranker_enabled else None,
        request.app.state.llm_provider,
    )


@router.post("/query")
def run_query(
    body: QueryRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> QueryResponseOut | QueryPollOut:
    """Execute or enqueue an authorized grounded RAG query."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, body.workspace_id)

    req_sources: tuple[str, ...] | None = None
    if body.source_types:
        for src in body.source_types:
            if src not in ctx.allowed_sources:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Source '{src}' is not permitted for this principal",
                )
        req_sources = tuple(body.source_types)

    emb, reranker, llm = _get_runtime_providers(request, settings)
    job_mgr: QueryJobManager = request.app.state.query_jobs

    if not body.async_mode:
        resp, _ = execute_rag_query(
            session_factory,
            settings=settings,
            principal_id=principal_id,
            workspace_id=ctx.workspace_id,
            scope_keys=ctx.scope_keys,
            question=body.question,
            embedding_provider=emb,
            reranker=reranker,
            llm_provider=llm,
            source_types=req_sources,
            include_debug=body.include_debug,
        )
        return resp

    try:
        job = job_mgr.create_job(
            principal_id,
            ctx.workspace_id,
            session_factory=session_factory,
            scope_keys=ctx.scope_keys,
            question=body.question,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc

    def _worker() -> None:
        resp, pkt = execute_rag_query(
            session_factory,
            settings=settings,
            principal_id=principal_id,
            workspace_id=ctx.workspace_id,
            scope_keys=ctx.scope_keys,
            question=body.question,
            embedding_provider=emb,
            reranker=reranker,
            llm_provider=llm,
            source_types=req_sources,
            include_debug=body.include_debug,
            query_id=job.query_id,
            job_ref=job,
        )
        with job.lock:
            job.packet = pkt
            job.response = resp
            job.stage = "completed"
        job_mgr.persist_job_state(job, session_factory=session_factory, scope_keys=ctx.scope_keys)

    threading.Thread(target=_worker, daemon=True).start()
    return QueryPollOut(query_id=job.query_id, stage=job.stage, completed=False, result=None)


@router.get("/queries/{query_id}", response_model=QueryPollOut)
def poll_query(
    query_id: str,
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=64),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> QueryPollOut:
    """Poll an async query; revalidates principal and evidence revisions on every poll."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)

    job_mgr: QueryJobManager = request.app.state.query_jobs
    job = job_mgr.get_job(
        query_id,
        session_factory=session_factory,
        workspace_id=ctx.workspace_id,
        scope_keys=ctx.scope_keys,
    )
    if job is None or job.principal_id != principal_id or job.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Query job not found")

    with job.lock:
        if job.response is None:
            return QueryPollOut(
                query_id=job.query_id, stage=job.stage, completed=False, result=None
            )
        resp = job.response
        pkt = job.packet

    # Mandatory authorization + evidence revision recheck on every poll
    if pkt is not None and resp.status == "answered":
        with session_factory() as session:
            with session.begin():
                set_rls_context(session, ctx.workspace_id, ctx.scope_keys)
                still_valid, _ = recheck_packet_freshness_and_auth(
                    session,
                    principal_id=principal_id,
                    workspace_id=ctx.workspace_id,
                    packet=pkt,
                )
                if not still_valid:
                    resp = QueryResponseOut(
                        query_id=resp.query_id,
                        status="evidence_changed",
                        stage="completed",
                        route=resp.route,
                        limitations=[
                            "Authorization or evidence revisions changed since generation."
                        ],
                        freshness=resp.freshness,
                        generation=resp.generation,
                        timings_ms=resp.timings_ms,
                    )

    return QueryPollOut(
        query_id=job.query_id, stage="completed", completed=True, result=resp
    )


async def _authorize_teams_service_call(
    request: Request,
    settings: Settings,
    *,
    requested_workspace_id: str | None = None,
):
    body_bytes = await request.body()
    tenant_id = request.headers.get("X-Teams-Tenant-Id", "")
    user_id = request.headers.get("X-Teams-User-Id", "")
    conv_type = request.headers.get("X-Teams-Conversation-Type", "")
    conv_id = request.headers.get("X-Teams-Conversation-Id", "")

    verify_service_request(
        settings=settings,
        service_id=request.headers.get("X-Sarathi-Service-Id"),
        timestamp_hdr=request.headers.get("X-Sarathi-Timestamp"),
        nonce_hdr=request.headers.get("X-Sarathi-Nonce"),
        signature_hdr=request.headers.get("X-Sarathi-Signature"),
        method=request.method,
        path=request.url.path,
        query_string=request.url.query,
        body_bytes=body_bytes,
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_type=conv_type,
        conversation_id=conv_id,
        session_factory=_get_session_factory(request),
    )

    identity_ctx = resolve_teams_pilot_identity(
        settings,
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_type=conv_type,
        conversation_id=conv_id,
        requested_workspace_id=requested_workspace_id,
    )

    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ensure_demo_seed_data(session)
            principal = session.execute(
                select(Principal).where(Principal.username == identity_ctx.principal_username)
            ).scalar_one_or_none()
            if principal is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Mapped principal not found",
                )
            ws_ctx = authorize_workspace_access(
                session,
                principal.id,
                principal.username,
                identity_ctx.workspace_id,
            )
            if conv_type.lower() in {"team", "channel", "groupchat"}:
                audience = session.execute(
                    select(SharedConversationAudience).where(
                        SharedConversationAudience.tenant_id == tenant_id,
                        SharedConversationAudience.conversation_id == conv_id,
                        SharedConversationAudience.workspace_id == identity_ctx.workspace_id,
                        SharedConversationAudience.revoked_at.is_(None),
                    )
                ).scalar_one_or_none()
                if audience is None and settings.auth_mode == "enterprise":
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Shared conversation audience policy is not configured",
                    )
                if audience is not None:
                    ws_ctx = authorize_workspace_access(
                        session,
                        principal.id,
                        principal.username,
                        identity_ctx.workspace_id,
                        restricted_scopes=tuple(audience.allowed_scopes),
                        restricted_sources=tuple(audience.allowed_sources),
                    )
    return principal.id, principal.username, ws_ctx, identity_ctx


@router.post("/teams/query")
async def run_teams_query(
    body: TeamsQueryRequest,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
):
    """Authenticated service-to-service RAG query endpoint for sarathi-teams-bot."""
    principal_id, _username, ctx, identity_ctx = await _authorize_teams_service_call(
        request,
        settings,
        requested_workspace_id=body.workspace_id,
    )
    activity_id = request.headers.get("X-Teams-Activity-Id", "").strip()
    if activity_id:
        with _get_session_factory(request)() as session:
            with session.begin():
                if not check_and_record_teams_activity(
                    session,
                    tenant_id=identity_ctx.tenant_id,
                    conversation_id=identity_ctx.conversation_id,
                    activity_id=activity_id,
                    ttl_seconds=settings.replay_retention_seconds,
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Duplicate Teams activity",
                    )

    if not is_approved_synthetic_question(body.question):
        return QueryResponseOut(
            query_id=str(uuid.uuid4()),
            status="insufficient_evidence",
            stage="completed",
            route="policy_blocked",
            limitations=[
                "Unsupported free-text question: Sarathi is operating in synthetic pilot "
                "mode and accepts approved synthetic questions or exact PAY-1xx status queries."
            ],
            freshness={"mode": "fixture"},
            generation={"provider": "policy_guard", "model": "none"},
            timings_ms={"total_ms": 0.0},
        )

    req_sources: tuple[str, ...] | None = None
    if body.source_types:
        for src in body.source_types:
            if src not in ctx.allowed_sources:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Source '{src}' is not permitted for this principal",
                )
        req_sources = tuple(body.source_types)

    session_factory = _get_session_factory(request)
    emb, reranker, llm = _get_runtime_providers(request, settings)
    job_mgr: QueryJobManager = request.app.state.query_jobs

    if not body.async_mode:
        resp, _ = execute_rag_query(
            session_factory,
            settings=settings,
            principal_id=principal_id,
            workspace_id=ctx.workspace_id,
            scope_keys=ctx.scope_keys,
            question=body.question,
            embedding_provider=emb,
            reranker=reranker,
            llm_provider=llm,
            source_types=req_sources,
            include_debug=False,
        )
        return resp

    try:
        job = job_mgr.create_job(
            principal_id,
            ctx.workspace_id,
            session_factory=session_factory,
            scope_keys=ctx.scope_keys,
            question=body.question,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc

    owners = getattr(request.app.state, "teams_job_owners", None)
    if owners is None:
        owners = {}
        request.app.state.teams_job_owners = owners
    owners[job.query_id] = (
        identity_ctx.tenant_id,
        identity_ctx.user_id,
        identity_ctx.conversation_id,
    )

    def _worker() -> None:
        resp, pkt = execute_rag_query(
            session_factory,
            settings=settings,
            principal_id=principal_id,
            workspace_id=ctx.workspace_id,
            scope_keys=ctx.scope_keys,
            question=body.question,
            embedding_provider=emb,
            reranker=reranker,
            llm_provider=llm,
            source_types=req_sources,
            include_debug=False,
            query_id=job.query_id,
            job_ref=job,
        )
        with job.lock:
            job.packet = pkt
            job.response = resp
            job.stage = "completed"
        job_mgr.persist_job_state(job, session_factory=session_factory, scope_keys=ctx.scope_keys)

    threading.Thread(target=_worker, daemon=True).start()
    return QueryPollOut(query_id=job.query_id, stage=job.stage, completed=False, result=None)


@router.get("/teams/queries/{query_id}", response_model=QueryPollOut)
async def poll_teams_query(
    query_id: str,
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> QueryPollOut:
    """Authenticated async Teams query polling with mandatory ACL & freshness recheck."""
    principal_id, _username, ctx, identity_ctx = await _authorize_teams_service_call(
        request, settings
    )
    session_factory = _get_session_factory(request)
    job_mgr: QueryJobManager = request.app.state.query_jobs
    job = job_mgr.get_job(
        query_id,
        session_factory=session_factory,
        workspace_id=ctx.workspace_id,
        scope_keys=ctx.scope_keys,
    )
    owners = getattr(request.app.state, "teams_job_owners", {})
    owner_key = owners.get(query_id)
    expected_owner = (
        identity_ctx.tenant_id,
        identity_ctx.user_id,
        identity_ctx.conversation_id,
    )
    if (
        job is None
        or job.principal_id != principal_id
        or job.workspace_id != ctx.workspace_id
        or owner_key != expected_owner
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Query job not found")

    with job.lock:
        if job.response is None:
            return QueryPollOut(
                query_id=job.query_id, stage=job.stage, completed=False, result=None
            )
        resp = job.response
        pkt = job.packet

    if pkt is not None and resp.status == "answered":
        with session_factory() as session:
            with session.begin():
                set_rls_context(session, ctx.workspace_id, ctx.scope_keys)
                still_valid, _ = recheck_packet_freshness_and_auth(
                    session,
                    principal_id=principal_id,
                    workspace_id=ctx.workspace_id,
                    packet=pkt,
                )
                if not still_valid:
                    resp = QueryResponseOut(
                        query_id=resp.query_id,
                        status="evidence_changed",
                        stage="completed",
                        route=resp.route,
                        limitations=[
                            "Authorization or evidence revisions changed since generation."
                        ],
                        freshness=resp.freshness,
                        generation=resp.generation,
                        timings_ms=resp.timings_ms,
                    )

    return QueryPollOut(
        query_id=job.query_id, stage="completed", completed=True, result=resp
    )


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job_status(
    job_id: uuid.UUID,
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=64),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> JobOut:
    """Poll persisted job status scoped to the authorized workspace."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            job = session.execute(
                select(IndexJob).where(
                    IndexJob.id == job_id,
                    IndexJob.workspace_id == ctx.workspace_id,
                )
            ).scalar_one_or_none()
            if job is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Job not found",
                )
            return JobOut(
                job_id=job.id,
                workspace_id=job.workspace_id,
                job_type=job.job_type,
                status=job.status,
                total_items=job.total_items,
                processed_items=job.processed_items,
                error_message=job.error_message,
                started_at=job.started_at,
                finished_at=job.finished_at,
            )


@router.get("/evidence/{record_id}", response_model=EvidenceOut)
def get_evidence(
    record_id: uuid.UUID,
    request: Request,
    workspace_id: str = Query(..., min_length=1, max_length=64),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> EvidenceOut:
    """Return authorized active evidence after server-side scope + RLS verification."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            result = get_authorized_evidence(
                session,
                workspace_id=ctx.workspace_id,
                allowed_scopes=ctx.scope_keys,
                record_id=record_id,
            )
            if result is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Evidence record not found or not authorized",
                )
            record, rev = result
            payload = rev.raw_payload if isinstance(rev.raw_payload, dict) else {}
            author = payload.get("author") or payload.get("assignee") or payload.get("reporter")
            locator: dict = {}
            for k in ("path", "repository", "revision", "conversation_id", "channel", "issue_key"):
                if payload.get(k) is not None:
                    locator[k] = payload.get(k)
            ws = session.execute(
                select(Workspace).where(Workspace.id == record.workspace_id)
            ).scalar_one()
            return EvidenceOut(
                record_id=record.id,
                revision_id=rev.id,
                workspace_id=record.workspace_id,
                source_type=record.source_type,
                external_id=record.external_id,
                project_key=record.project_key,
                title=record.title,
                origin_url=record.origin_url,
                normalized_text=rev.normalized_text,
                content_hash=rev.content_hash,
                revision_number=rev.revision_number,
                event_time=rev.event_time,
                ingested_at=rev.ingested_at,
                author=str(author) if author else None,
                source_locator=locator,
                is_synthetic=ws.is_synthetic,
            )


@router.get("/ops/summary")
def get_ops_summary(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    workspace_id: str = Query(..., min_length=1, max_length=64),
    principal_info: tuple[uuid.UUID, str] = Depends(resolve_principal_from_header),
) -> dict:
    """Return non-secret operational metrics (queue depth, failures, sync freshness, denials)."""
    principal_id, username = principal_info
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        with session.begin():
            ctx = authorize_workspace_access(session, principal_id, username, workspace_id)
            queued = (
                session.execute(
                    select(func.count())
                    .select_from(IndexJob)
                    .where(
                        IndexJob.workspace_id == ctx.workspace_id,
                        IndexJob.status.in_(("queued", "retrying", "running")),
                    )
                ).scalar()
                or 0
            )
            failed = (
                session.execute(
                    select(func.count())
                    .select_from(IndexJob)
                    .where(
                        IndexJob.workspace_id == ctx.workspace_id,
                        IndexJob.status == "failed",
                    )
                ).scalar()
                or 0
            )
            denials = (
                session.execute(
                    select(func.count())
                    .select_from(SecurityAuditEvent)
                    .where(SecurityAuditEvent.outcome == "deny")
                ).scalar()
                or 0
            )
            syncs = (
                session.execute(
                    select(SyncStatus).where(SyncStatus.workspace_id == ctx.workspace_id)
                )
                .scalars()
                .all()
            )
            worker = getattr(request.app.state, "sync_worker", None)
            return {
                "workspace_id": ctx.workspace_id,
                "worker_running": bool(worker and worker.is_running),
                "scheduler_enabled": settings.sync_scheduler_enabled,
                "queue_depth": int(queued),
                "failed_jobs": int(failed),
                "auth_denials": int(denials),
                "sync_freshness": {
                    s.source_type: {
                        "enabled": s.enabled,
                        "last_success_at": (
                            s.last_success_at.isoformat() if s.last_success_at else None
                        ),
                        "last_error": s.last_error,
                    }
                    for s in syncs
                },
            }
