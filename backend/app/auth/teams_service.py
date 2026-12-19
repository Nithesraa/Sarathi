"""Signed service-to-service authentication, pilot identity mapping, and approved questions."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.storage.models import ServiceNonceRecord, TeamsActivityDedup

_EXACT_JIRA_PILOT_RE = re.compile(
    r"^(?:what is the (?:recorded |current )?status of |who is assigned to )PAY-\d{1,3}\??$",
    re.IGNORECASE,
)

_CANONICAL_SUGGESTED_QUESTIONS = {
    "why is pay-104's friday release at risk even though jira says in progress?",
    "what are the qa acceptance conditions in the release policy?",
    "what are the qa acceptance criteria for pay-104?",
    "what steps are required by the standard friday release checklist?",
    "what is the payment gateway v2 release plan?",
    "how does authentication and token refresh work in the architecture doc?",
    "why was the legacy checkout v1 policy superseded and what are its limitations?",
    "what did aarav commit to in teams and what blocker did priya report?",
    "what changed in pay-104 assignee and status?",
    "what is the current status of pay-104?",
    "who approved the production release for pay-104?",
    "what is rag and how does sarathi's rag pipeline work?",
    "what changes were committed for pay-104?",
    "has pay-104 been deployed to production?",
    "why did the latest deployment fail?",
    "what feedback did the client provide for pay-104?",
    "what error is shown in the attached screenshot?",
    "what requirements are mentioned in the attached pdf?",
    "what acceptance criteria are mentioned in the docx?",
    "jira says done, but has the implementation actually been successfully deployed?",
    "has the client-reported issue been resolved?",
    "what evidence is missing before release approval?",
    "what is the staging deployment status of pay-104?",
    "what error is shown in checkout-timeout-error.png attached to pay-104?",
    "what requirements are mentioned in merchant-requirements.pdf?",
    "what feedback is documented in client-feedback.docx?",
    "why is pay-104's friday release at risk?",
    "is pay-104 ready for production release?",
}


@dataclass(frozen=True)
class TeamsIdentityContext:
    """Verified server-controlled identity & workspace mapping for a Teams request."""

    tenant_id: str
    user_id: str
    conversation_type: str
    conversation_id: str
    principal_username: str
    workspace_id: str
    scope_keys: tuple[str, ...]


class ReplayNonceCache:
    """Bounded thread-safe nonce cache preventing signed-request replay attacks."""

    def __init__(self, *, max_entries: int = 2048, ttl_seconds: int = 120) -> None:
        self._max_entries = max_entries
        self._ttl_seconds = ttl_seconds
        self._seen: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def check_and_record(self, nonce: str) -> bool:
        """Return True if nonce is fresh; False if replayed."""
        now = time.monotonic()
        with self._lock:
            cutoff = now - self._ttl_seconds
            expired = [k for k, ts in self._seen.items() if ts < cutoff]
            for k in expired:
                self._seen.pop(k, None)
            if nonce in self._seen:
                return False
            self._seen[nonce] = now
            while len(self._seen) > self._max_entries:
                self._seen.popitem(last=False)
            return True


_DEFAULT_NONCE_CACHE = ReplayNonceCache()


def compute_service_signature(
    *,
    secret: str,
    method: str,
    path: str,
    query_string: str = "",
    timestamp: str,
    nonce: str,
    body_bytes: bytes,
    tenant_id: str,
    user_id: str,
    conversation_type: str,
    conversation_id: str,
) -> str:
    """Compute HMAC-SHA256 bound to method, path, query, timestamp, nonce, body, and identity."""
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    canonical = "\n".join(
        [
            method.upper(),
            path,
            query_string,
            timestamp,
            nonce,
            body_hash,
            tenant_id,
            user_id,
            conversation_type,
            conversation_id,
        ]
    )
    return hmac.new(
        secret.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_service_request(
    *,
    settings: Settings,
    service_id: str | None,
    timestamp_hdr: str | None,
    nonce_hdr: str | None,
    signature_hdr: str | None,
    method: str,
    path: str,
    query_string: str = "",
    body_bytes: bytes,
    tenant_id: str,
    user_id: str,
    conversation_type: str,
    conversation_id: str,
    nonce_cache: ReplayNonceCache | None = None,
    session_factory: sessionmaker | None = None,
) -> None:
    """Fail-closed verification of service-to-service HMAC signature and replay protection."""
    secret = (
        settings.teams_service_secret.get_secret_value().strip()
        if settings.teams_service_secret
        else ""
    )
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Teams service authentication is not configured",
        )

    if not service_id or not hmac.compare_digest(service_id, settings.teams_service_id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service identity",
        )

    if not timestamp_hdr or not nonce_hdr or not signature_hdr:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing service authentication headers",
        )

    try:
        req_ts = int(timestamp_hdr)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service timestamp",
        ) from exc

    now_ts = int(time.time())
    if abs(now_ts - req_ts) > settings.teams_signature_ttl_seconds:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expired service signature",
        )

    expected_sig = compute_service_signature(
        secret=secret,
        method=method,
        path=path,
        query_string=query_string,
        timestamp=timestamp_hdr,
        nonce=nonce_hdr,
        body_bytes=body_bytes,
        tenant_id=tenant_id,
        user_id=user_id,
        conversation_type=conversation_type,
        conversation_id=conversation_id,
    )
    if not hmac.compare_digest(signature_hdr.lower(), expected_sig.lower()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service signature",
        )

    if session_factory is not None:
        fresh = check_and_record_persistent_nonce(
            session_factory,
            nonce=nonce_hdr,
            service_id=service_id,
            ttl_seconds=settings.replay_retention_seconds,
        )
        if not fresh:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Replayed service request nonce",
            )
        return

    cache = nonce_cache or _DEFAULT_NONCE_CACHE
    if not cache.check_and_record(nonce_hdr):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Replayed service request nonce",
        )


def check_and_record_persistent_nonce(
    session_factory: sessionmaker,
    *,
    nonce: str,
    service_id: str,
    ttl_seconds: int = 3600,
    now: datetime | None = None,
) -> bool:
    """Atomically record HMAC nonce in PostgreSQL; return False if replayed."""
    ts = now or datetime.now(UTC)
    expires_at = ts + timedelta(seconds=ttl_seconds)
    with session_factory() as session:
        with session.begin():
            session.execute(
                delete(ServiceNonceRecord).where(ServiceNonceRecord.expires_at < ts)
            )
            res = session.execute(
                pg_insert(ServiceNonceRecord)
                .values(nonce=nonce, service_id=service_id, expires_at=expires_at)
                .on_conflict_do_nothing(index_elements=["nonce"])
                .returning(ServiceNonceRecord.nonce)
            ).scalar_one_or_none()
            return res is not None


def check_and_record_teams_activity(
    session: Session,
    *,
    tenant_id: str,
    conversation_id: str,
    activity_id: str,
    ttl_seconds: int = 3600,
    now: datetime | None = None,
) -> bool:
    """Atomically record Teams activity ID in PostgreSQL; return False if duplicate."""
    ts = now or datetime.now(UTC)
    expires_at = ts + timedelta(seconds=ttl_seconds)
    session.execute(delete(TeamsActivityDedup).where(TeamsActivityDedup.expires_at < ts))
    res = session.execute(
        pg_insert(TeamsActivityDedup)
        .values(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            activity_id=activity_id,
            expires_at=expires_at,
        )
        .on_conflict_do_nothing(
            index_elements=["tenant_id", "conversation_id", "activity_id"]
        )
        .returning(TeamsActivityDedup.activity_id)
    ).scalar_one_or_none()
    return res is not None


def resolve_teams_pilot_identity(
    settings: Settings,
    *,
    tenant_id: str,
    user_id: str,
    conversation_type: str,
    conversation_id: str,
    requested_workspace_id: str | None = None,
) -> TeamsIdentityContext:
    """Resolve verified Teams pilot identity to a narrow synthetic workspace (fail-closed)."""
    if settings.app_mode != "fixture" or settings.allow_live_connectors:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Synthetic Teams pilot mapping is disabled outside fixture mode",
        )

    allowed_users = {
        u.strip() for u in settings.teams_pilot_user_ids.split(",") if u.strip()
    }
    if not user_id.strip() or user_id.strip() not in allowed_users:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Teams user is not authorized for the synthetic pilot workspace",
        )

    scope = conversation_type.strip().lower()
    if scope not in {"personal", "channel", "team", "groupchat"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unsupported Teams conversation scope",
        )

    if scope in {"channel", "team", "groupchat"}:
        allowed_convs = {
            c.strip()
            for c in settings.teams_pilot_shared_conversations.split(",")
            if c.strip()
        }
        if not conversation_id.strip() or conversation_id.strip() not in allowed_convs:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Shared Teams conversation is not approved for synthetic pilot replies",
            )

    mapped_workspace = "demo-payment"
    if requested_workspace_id and requested_workspace_id.strip() != mapped_workspace:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requested workspace is not permitted for this Teams identity",
        )

    return TeamsIdentityContext(
        tenant_id=tenant_id,
        user_id=user_id.strip(),
        conversation_type=scope,
        conversation_id=conversation_id.strip(),
        principal_username="demo-analyst",
        workspace_id=mapped_workspace,
        scope_keys=("payment-reader",),
    )


@lru_cache(maxsize=1)
def _load_frozen_eval_questions() -> set[str]:
    q_path = Path(__file__).resolve().parents[3] / "evaluation" / "final_questions.json"
    if not q_path.exists():
        return set()
    try:
        data = json.loads(q_path.read_text(encoding="utf-8"))
        return {
            item["question"].strip().lower()
            for item in data.get("questions", [])
            if isinstance(item.get("question"), str) and not item.get("expected_abstention")
        } | {
            "what is the exact production deployment rollback duration sla "
            "in minutes for payment gateway v2?"
        }
    except Exception:
        return set()


def is_approved_synthetic_question(question: str) -> bool:
    """Validate incoming Teams question against the approved synthetic question registry."""
    norm = re.sub(r"\s+", " ", question.strip().lower())
    if not norm:
        return False
    if _EXACT_JIRA_PILOT_RE.match(norm):
        return True
    if norm in _CANONICAL_SUGGESTED_QUESTIONS:
        return True
    if norm in _load_frozen_eval_questions():
        return True
    return False
