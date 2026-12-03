"""GitHub Markdown ingestion adapters (fixture/local and read-only live)."""

from __future__ import annotations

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
from app.normalization.parsers import extract_markdown_title
from app.storage.ids import sha256_text


class GitHubFixtureConnector(BaseConnector):
    """Ingest Markdown files from a fixture directory or approved local checkout."""

    source_type = "github"
    mode = "fixture"

    def __init__(self, is_builtin_fixture: bool = True, max_bytes: int = MAX_SOURCE_FILE_BYTES):
        self.is_builtin_fixture = is_builtin_fixture
        self.max_bytes = max_bytes

    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Scan configured root_dir for .md/.markdown files."""
        workspace_id = str(scope["workspace_id"])
        access_scope_key = str(scope["access_scope_key"])
        project_key = str(scope.get("project_key", "PAY"))
        repository = str(scope.get("repository", f"sarathi-demo/{workspace_id}"))
        root_dir = Path(scope["root_dir"]).resolve()

        if not root_dir.is_dir():
            raise ConnectorError(f"GitHub source directory does not exist: {root_dir}")

        md_files = sorted(
            p
            for p in root_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in {".md", ".markdown"}
        )

        records: list[NormalizedRecordInput] = []
        for md_path in md_files:
            rel_path = md_path.relative_to(root_dir).as_posix()
            raw_text = safe_read_utf8(md_path, root_dir, max_bytes=self.max_bytes)
            title = extract_markdown_title(raw_text, fallback=rel_path)
            version_hash = sha256_text(raw_text)
            records.append(
                NormalizedRecordInput(
                    workspace_id=workspace_id,
                    source_type="github",
                    external_id=f"{repository}:{rel_path}",
                    project_key=project_key,
                    title=title,
                    access_scope_key=access_scope_key,
                    version_hash=version_hash,
                    raw_payload={
                        "repository": repository,
                        "file_path": rel_path,
                        "revision": version_hash[:12],
                        "raw_markdown": raw_text,
                        "is_synthetic": self.is_builtin_fixture,
                    },
                    normalized_text=raw_text.strip(),
                    origin_url=None if self.is_builtin_fixture else f"file://{md_path}",
                    is_synthetic=self.is_builtin_fixture,
                )
            )

        return ConnectorResult(
            records=tuple(records),
            next_cursor=None,
            sync_metadata={"mode": self.mode, "repository": repository, "count": len(records)},
            authoritative_snapshot=True,
        )


class GitHubLiveConnector(BaseConnector):
    """Read-only GitHub Contents API connector (labelled live_unverified until tenant-tested)."""

    source_type = "github"
    mode = "live_unverified"

    def __init__(
        self,
        base_url: str = "https://api.github.com",
        token: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._client = client

    def fetch(self, scope: dict[str, Any], cursor: str | None = None) -> ConnectorResult:
        """Fetch Markdown files from allowlisted GitHub repository/ref/path."""
        workspace_id = str(scope["workspace_id"])
        access_scope_key = str(scope["access_scope_key"])
        project_key = str(scope.get("project_key", "PAY"))
        repository = str(scope["repository"])
        ref = str(scope.get("ref", "main"))
        path_prefix = str(scope.get("path", "docs")).strip("/")

        headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        own_client = self._client is None
        client = self._client or httpx.Client()
        records: list[NormalizedRecordInput] = []
        try:
            url = f"{self.base_url}/repos/{repository}/contents/{path_prefix}"
            resp = request_with_retry(client, "GET", url, headers=headers, params={"ref": ref})
            items = resp.json()
            if not isinstance(items, list):
                raise ConnectorError("Unexpected GitHub Contents API response format")

            for item in items:
                if item.get("type") != "file":
                    continue
                name = str(item.get("name", ""))
                if not name.lower().endswith((".md", ".markdown")):
                    continue
                dl_url = item.get("download_url")
                if not dl_url:
                    continue
                file_resp = request_with_retry(client, "GET", str(dl_url), headers=headers)
                raw_text = file_resp.text
                rel_path = str(item.get("path", name))
                sha = str(item.get("sha") or sha256_text(raw_text))
                records.append(
                    NormalizedRecordInput(
                        workspace_id=workspace_id,
                        source_type="github",
                        external_id=f"{repository}:{rel_path}",
                        project_key=project_key,
                        title=extract_markdown_title(raw_text, fallback=rel_path),
                        access_scope_key=access_scope_key,
                        version_hash=sha,
                        raw_payload={
                            "repository": repository,
                            "file_path": rel_path,
                            "revision": sha,
                            "raw_markdown": raw_text,
                            "is_synthetic": False,
                        },
                        normalized_text=raw_text.strip(),
                        origin_url=item.get("html_url"),
                        is_synthetic=False,
                    )
                )
        finally:
            if own_client:
                client.close()

        return ConnectorResult(
            records=tuple(records),
            next_cursor=None,
            sync_metadata={"mode": self.mode, "repository": repository, "ref": ref},
            authoritative_snapshot=True,
        )
