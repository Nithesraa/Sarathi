"""Jira JSON & Jira Cloud REST v3 read-only ingestion adapters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from app.connectors.base import (
    MAX_SOURCE_FILE_BYTES,
    BaseConnector,
    ConnectorError,
    ConnectorResult,
    DeliveryEventInput,
    JiraSnapshotInput,
    NormalizedRecordInput,
    request_with_retry,
    safe_read_utf8,
)
from app.normalization.parsers import adf_to_text, parse_iso_datetime
from app.storage.ids import sha256_text


def _normalize_jira_issue(
    *,
    workspace_id: str,
    access_scope_key: str,
    issue: dict[str, Any],
    is_synthetic: bool,
) -> NormalizedRecordInput:
    issue_key = str(issue.get("issue_key") or "").strip()
    if not issue_key:
        raise ConnectorError("Jira issue missing issue_key")

    project_key = str(issue.get("project_key") or issue_key.split("-")[0])
    summary = str(issue.get("summary") or "")
    status = str(issue.get("status") or "Unknown")
    priority = issue.get("priority")
    assignee = issue.get("assignee")
    due_date = parse_iso_datetime(issue.get("due_date"))
    updated_at = parse_iso_datetime(issue.get("updated_at"))

    if "description_adf" in issue and issue["description_adf"] is not None:
        desc_text = adf_to_text(issue["description_adf"])
    else:
        desc_text = str(issue.get("description_text") or "")

    links = issue.get("issue_links") or []
    link_lines = [
        f"- {lnk.get('type', 'relates to')} {lnk.get('target_key', '')}".strip()
        for lnk in links
    ]

    comments = issue.get("comments") or []
    changelog = issue.get("changelog") or []

    events: list[DeliveryEventInput] = []
    comment_lines: list[str] = []
    for c in comments:
        c_time = parse_iso_datetime(c.get("created_at"))
        c_author = c.get("author")
        c_body = str(c.get("body") or "")
        comment_lines.append(f"[{c.get('created_at', '')}] {c_author}: {c_body}")
        if c_time is not None:
            events.append(
                DeliveryEventInput(
                    issue_key=issue_key,
                    event_type="comment",
                    actor=c_author,
                    summary=c_body,
                    event_time=c_time,
                    event_metadata={"comment_id": c.get("comment_id")},
                )
            )

    changelog_lines: list[str] = []
    for chg in changelog:
        chg_time = parse_iso_datetime(chg.get("created_at"))
        field_name = str(chg.get("field") or "field")
        from_val = str(chg.get("from_value") or "")
        to_val = str(chg.get("to_value") or "")
        msg = f"{field_name}: {from_val} -> {to_val}"
        changelog_lines.append(f"[{chg.get('created_at', '')}] {chg.get('author')}: {msg}")
        if chg_time is not None:
            events.append(
                DeliveryEventInput(
                    issue_key=issue_key,
                    event_type="changelog",
                    actor=chg.get("author"),
                    summary=msg,
                    event_time=chg_time,
                    event_metadata={
                        "event_id": chg.get("event_id"),
                        "field": field_name,
                        "from_value": from_val,
                        "to_value": to_val,
                    },
                )
            )

    sections = [
        f"Issue: {issue_key} — {summary}",
        f"Status: {status} | Priority: {priority or 'Unspecified'} | "
        f"Assignee: {assignee or 'Unassigned'} | Due: {issue.get('due_date') or 'None'}",
    ]
    if desc_text:
        sections.append(f"Description:\n{desc_text}")
    if link_lines:
        sections.append("Links:\n" + "\n".join(link_lines))
    if comment_lines:
        sections.append("Comments:\n" + "\n".join(comment_lines))
    if changelog_lines:
        sections.append("Changelog:\n" + "\n".join(changelog_lines))

    normalized_text = "\n\n".join(sections)
    version_hash = sha256_text(json.dumps(issue, sort_keys=True, ensure_ascii=False))

    return NormalizedRecordInput(
        workspace_id=workspace_id,
        source_type="jira",
        external_id=issue_key,
        project_key=project_key,
        title=f"{issue_key}: {summary}",
        access_scope_key=access_scope_key,
        version_hash=version_hash,
        raw_payload={**issue, "is_synthetic": is_synthetic},
        normalized_text=normalized_text,
        event_time=updated_at,
        is_synthetic=is_synthetic,
        jira_snapshot=JiraSnapshotInput(
            issue_key=issue_key,
            project_key=project_key,
            summary=summary,
            status=status,
            priority=priority,
            assignee=assignee,
            due_date=due_date,
        ),
        delivery_events=tuple(sorted(events, key=lambda e: e.event_time)),
    )


class JiraFixtureConnector(BaseConnector):
    """Ingest Jira issues from structured JSON fixture/export."""

    source_type = "jira"
    mode = "fixture"

    def __init__(self, is_builtin_fixture: bool = True, max_bytes: int = MAX_SOURCE_FILE_BYTES):
        self.is_builtin_fixture = is_builtin_fixture
        self.max_bytes = max_bytes

    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Load issues.json from scope['file_path']."""
        workspace_id = str(scope["workspace_id"])
        access_scope_key = str(scope["access_scope_key"])
        file_path = Path(scope["file_path"])
        allowed_root = Path(scope.get("allowed_root", file_path.parent))

        raw_str = safe_read_utf8(file_path, allowed_root, max_bytes=self.max_bytes)
        try:
            payload = json.loads(raw_str)
        except json.JSONDecodeError as exc:
            raise ConnectorError(f"Malformed Jira JSON in {file_path.name}: {exc}") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("issues"), list):
            raise ConnectorError("Jira JSON must be an object with an 'issues' list")

        records = tuple(
            _normalize_jira_issue(
                workspace_id=workspace_id,
                access_scope_key=access_scope_key,
                issue=issue,
                is_synthetic=self.is_builtin_fixture,
            )
            for issue in payload["issues"]
        )
        return ConnectorResult(
            records=records,
            next_cursor=None,
            sync_metadata={
                "mode": self.mode,
                "as_of": payload.get("as_of"),
                "issue_count": len(records),
            },
            authoritative_snapshot=True,
        )


class JiraLiveConnector(BaseConnector):
    """Read-only Jira Cloud REST v3 connector (live_unverified until tenant-tested)."""

    source_type = "jira"
    mode = "live_unverified"

    def __init__(
        self,
        base_url: str,
        auth_header: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.auth_header = auth_header
        self._client = client

    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Query /rest/api/3/search/jql with bounded pagination and 429 retry."""
        workspace_id = str(scope["workspace_id"])
        access_scope_key = str(scope["access_scope_key"])
        jql = str(scope.get("jql", "ORDER BY updated DESC"))

        headers = {"Accept": "application/json"}
        if self.auth_header:
            headers["Authorization"] = self.auth_header

        own_client = self._client is None
        client = self._client or httpx.Client()
        issues: list[dict[str, Any]] = []
        next_token = cursor
        try:
            for _ in range(10):
                params: dict[str, Any] = {"jql": jql, "maxResults": 50}
                if next_token:
                    params["nextPageToken"] = next_token
                resp = request_with_retry(
                    client,
                    "GET",
                    f"{self.base_url}/rest/api/3/search/jql",
                    headers=headers,
                    params=params,
                )
                data = resp.json()
                for raw_issue in data.get("issues", []):
                    fields = raw_issue.get("fields") or {}
                    issues.append(
                        {
                            "issue_key": raw_issue.get("key"),
                            "project_key": (fields.get("project") or {}).get("key", "PAY"),
                            "summary": fields.get("summary", ""),
                            "status": (fields.get("status") or {}).get("name", "Unknown"),
                            "priority": (fields.get("priority") or {}).get("name"),
                            "assignee": (fields.get("assignee") or {}).get("displayName"),
                            "due_date": fields.get("duedate"),
                            "updated_at": fields.get("updated"),
                            "description_adf": fields.get("description"),
                            "comments": [],
                            "changelog": [],
                        }
                    )
                next_token = data.get("nextPageToken")
                if not next_token:
                    break
        finally:
            if own_client:
                client.close()

        records = tuple(
            _normalize_jira_issue(
                workspace_id=workspace_id,
                access_scope_key=access_scope_key,
                issue=item,
                is_synthetic=False,
            )
            for item in issues
        )
        return ConnectorResult(
            records=records,
            next_cursor=next_token,
            sync_metadata={"mode": self.mode, "jql": jql, "issue_count": len(records)},
            authoritative_snapshot=next_token is None,
        )
