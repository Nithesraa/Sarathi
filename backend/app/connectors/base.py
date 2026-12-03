"""Shared connector contract, safety limits, and HTTP retry helper."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

MAX_SOURCE_FILE_BYTES = 1_048_576  # 1 MiB safety limit per file


class ConnectorError(Exception):
    """Raised when a source file or connector response is invalid or fails."""


@dataclass(frozen=True)
class JiraSnapshotInput:
    """Typed current Jira issue snapshot."""

    issue_key: str
    project_key: str
    summary: str
    status: str
    priority: str | None
    assignee: str | None
    due_date: datetime | None


@dataclass(frozen=True)
class DeliveryEventInput:
    """Chronological comment or changelog event."""

    issue_key: str | None
    event_type: str
    actor: str | None
    summary: str
    event_time: datetime
    event_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedRecordInput:
    """Canonical normalized record produced by any source adapter."""

    workspace_id: str
    source_type: str
    external_id: str
    project_key: str
    title: str
    access_scope_key: str
    version_hash: str
    raw_payload: dict[str, Any]
    normalized_text: str
    origin_url: str | None = None
    event_time: datetime | None = None
    is_deleted: bool = False
    is_synthetic: bool = True
    jira_snapshot: JiraSnapshotInput | None = None
    delivery_events: tuple[DeliveryEventInput, ...] = ()


@dataclass(frozen=True)
class ConnectorResult:
    """Standard return contract for BaseConnector.fetch."""

    records: tuple[NormalizedRecordInput, ...]
    next_cursor: str | None
    sync_metadata: dict[str, Any]
    authoritative_snapshot: bool = True


class BaseConnector(ABC):
    """Abstract read-only source adapter."""

    source_type: str
    mode: str  # "fixture" | "live_unverified"

    @abstractmethod
    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Fetch and normalize records for the configured scope."""


def safe_read_utf8(
    file_path: Path,
    allowed_root: Path,
    max_bytes: int = MAX_SOURCE_FILE_BYTES,
) -> str:
    """Read a local file with path-traversal, size-limit, and strict UTF-8 checks."""
    resolved_root = allowed_root.resolve()
    resolved_file = file_path.resolve()
    if not resolved_file.is_relative_to(resolved_root):
        raise ConnectorError(f"Path traversal blocked: {file_path}")
    if not resolved_file.is_file():
        raise ConnectorError(f"Source file not found: {file_path}")
    size = resolved_file.stat().st_size
    if size > max_bytes:
        raise ConnectorError(f"Source file exceeds {max_bytes} byte limit: {file_path.name}")
    raw_bytes = resolved_file.read_bytes()
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConnectorError(f"Invalid UTF-8 in source file: {file_path.name}") from exc


def request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    max_retries: int = 2,
    backoff_seconds: float = 0.05,
) -> httpx.Response:
    """Execute a bounded HTTP request with 429 rate-limit retry handling."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            response = client.request(method, url, headers=headers, params=params, timeout=10.0)
            if response.status_code == 429 and attempt < max_retries:
                retry_after = response.headers.get("Retry-After")
                delay = (
                    float(retry_after)
                    if retry_after and retry_after.isdigit()
                    else backoff_seconds
                )
                time.sleep(min(delay, 1.0))
                continue
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt >= max_retries:
                raise ConnectorError(f"HTTP connector failure: {exc}") from exc
            time.sleep(backoff_seconds)
    raise ConnectorError(f"HTTP connector exhausted retries: {last_exc}")
