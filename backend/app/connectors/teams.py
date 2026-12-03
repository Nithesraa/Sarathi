"""Microsoft Teams JSON & Graph v1.0 read-only ingestion adapters."""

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
    NormalizedRecordInput,
    request_with_retry,
    safe_read_utf8,
)
from app.normalization.parsers import clean_teams_html, parse_iso_datetime
from app.storage.ids import sha256_text


def _normalize_conversation(
    *,
    workspace_id: str,
    access_scope_key: str,
    conv: dict[str, Any],
    is_synthetic: bool,
) -> NormalizedRecordInput:
    conv_id = str(conv.get("conversation_id") or "")
    if not conv_id:
        raise ConnectorError("Teams conversation missing conversation_id")

    channel_name = str(conv.get("channel_name") or conv_id)
    project_key = str(conv.get("project_key") or "PAY")
    raw_messages = conv.get("messages")
    if not isinstance(raw_messages, list):
        raise ConnectorError(f"Teams conversation {conv_id} messages must be a list")

    ordered = sorted(raw_messages, key=lambda m: str(m.get("created_at") or ""))
    lines: list[str] = []
    normalized_messages: list[dict[str, Any]] = []

    for msg in ordered:
        msg_id = str(msg.get("message_id") or "")
        if not msg_id:
            raise ConnectorError(f"Teams message in {conv_id} missing message_id")
        is_deleted = bool(msg.get("is_deleted", False))
        cleaned = (
            "[Message deleted]"
            if is_deleted
            else clean_teams_html(str(msg.get("body_html") or msg.get("body") or ""))
        )
        author = str(msg.get("author") or "Unknown")
        created_at = str(msg.get("created_at") or "")
        reply_to = msg.get("reply_to_id")
        edited_at = msg.get("edited_at")

        normalized_messages.append(
            {
                "message_id": msg_id,
                "reply_to_id": reply_to,
                "author": author,
                "created_at": created_at,
                "edited_at": edited_at,
                "is_deleted": is_deleted,
                "text": cleaned,
            }
        )
        reply_note = f" (reply to {reply_to})" if reply_to else ""
        edit_note = " [edited]" if edited_at else ""
        lines.append(f"[{created_at}] {author} ({msg_id}{reply_note}){edit_note}: {cleaned}")

    normalized_text = "\n".join(lines)
    latest_time = (
        parse_iso_datetime(str(ordered[-1].get("created_at"))) if ordered else None
    )
    version_hash = sha256_text(
        json.dumps(ordered, sort_keys=True, ensure_ascii=False)
    )

    return NormalizedRecordInput(
        workspace_id=workspace_id,
        source_type="teams",
        external_id=conv_id,
        project_key=project_key,
        title=f"Teams #{channel_name}",
        access_scope_key=access_scope_key,
        version_hash=version_hash,
        raw_payload={
            "conversation_id": conv_id,
            "channel_name": channel_name,
            "messages": ordered,
            "normalized_messages": normalized_messages,
            "is_synthetic": is_synthetic,
        },
        normalized_text=normalized_text,
        event_time=latest_time,
        is_synthetic=is_synthetic,
    )


class TeamsFixtureConnector(BaseConnector):
    """Ingest Microsoft Teams conversations from a structured JSON export."""

    source_type = "teams"
    mode = "fixture"

    def __init__(self, is_builtin_fixture: bool = True, max_bytes: int = MAX_SOURCE_FILE_BYTES):
        self.is_builtin_fixture = is_builtin_fixture
        self.max_bytes = max_bytes

    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Load conversations.json from scope['file_path']."""
        workspace_id = str(scope["workspace_id"])
        access_scope_key = str(scope["access_scope_key"])
        file_path = Path(scope["file_path"])
        allowed_root = Path(scope.get("allowed_root", file_path.parent))

        raw_str = safe_read_utf8(file_path, allowed_root, max_bytes=self.max_bytes)
        try:
            payload = json.loads(raw_str)
        except json.JSONDecodeError as exc:
            raise ConnectorError(f"Malformed Teams JSON in {file_path.name}: {exc}") from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("conversations"), list):
            raise ConnectorError("Teams JSON must be an object with a 'conversations' list")

        records = tuple(
            _normalize_conversation(
                workspace_id=workspace_id,
                access_scope_key=access_scope_key,
                conv=conv,
                is_synthetic=self.is_builtin_fixture,
            )
            for conv in payload["conversations"]
        )
        return ConnectorResult(
            records=records,
            next_cursor=None,
            sync_metadata={
                "mode": self.mode,
                "as_of": payload.get("as_of"),
                "conversation_count": len(records),
            },
            authoritative_snapshot=True,
        )


class TeamsLiveConnector(BaseConnector):
    """Read-only Microsoft Graph v1.0 chat messages connector (live_unverified)."""

    source_type = "teams"
    mode = "live_unverified"

    def __init__(
        self,
        access_token: str | None = None,
        graph_base_url: str = "https://graph.microsoft.com/v1.0",
        client: httpx.Client | None = None,
    ):
        self.graph_base_url = graph_base_url.rstrip("/")
        self.access_token = access_token
        self._client = client

    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Fetch messages via /chats/{chat_id}/messages following @odata.nextLink."""
        workspace_id = str(scope["workspace_id"])
        access_scope_key = str(scope["access_scope_key"])
        chat_id = str(scope["chat_id"])
        project_key = str(scope.get("project_key", "PAY"))

        headers = {"Accept": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"

        own_client = self._client is None
        client = self._client or httpx.Client()
        collected: list[dict[str, Any]] = []
        next_url: str | None = cursor or f"{self.graph_base_url}/chats/{chat_id}/messages"
        try:
            pages = 0
            while next_url and pages < 20:
                resp = request_with_retry(client, "GET", next_url, headers=headers)
                data = resp.json()
                for item in data.get("value", []):
                    collected.append(
                        {
                            "message_id": item.get("id"),
                            "reply_to_id": item.get("replyToId"),
                            "author": (
                                ((item.get("from") or {}).get("user") or {}).get("displayName")
                                or "Unknown"
                            ),
                            "created_at": item.get("createdDateTime"),
                            "edited_at": item.get("lastEditedDateTime"),
                            "is_deleted": item.get("deletedDateTime") is not None,
                            "body_html": (item.get("body") or {}).get("content", ""),
                        }
                    )
                next_url = data.get("@odata.nextLink")
                pages += 1
        finally:
            if own_client:
                client.close()

        rec = _normalize_conversation(
            workspace_id=workspace_id,
            access_scope_key=access_scope_key,
            conv={
                "conversation_id": chat_id,
                "channel_name": scope.get("channel_name", chat_id),
                "project_key": project_key,
                "messages": collected,
            },
            is_synthetic=False,
        )
        return ConnectorResult(
            records=(rec,),
            next_cursor=next_url,
            sync_metadata={"mode": self.mode, "chat_id": chat_id, "message_count": len(collected)},
            authoritative_snapshot=next_url is None,
        )
