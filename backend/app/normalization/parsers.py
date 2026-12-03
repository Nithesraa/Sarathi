"""Parsers for GitHub Markdown, Microsoft Teams HTML, and Jira ADF."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bs4 import BeautifulSoup


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    if not value:
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def extract_markdown_title(markdown_text: str, fallback: str) -> str:
    """Extract the first level-1 Markdown heading or return fallback."""
    for line in markdown_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip() or fallback
    return fallback


def clean_teams_html(body_html: str) -> str:
    """Clean Teams HTML while preserving @mentions, links, and readable text."""
    if not body_html:
        return ""
    soup = BeautifulSoup(body_html, "html.parser")

    for tag in soup(["script", "style"]):
        tag.decompose()

    for anchor in soup.find_all("a"):
        href = anchor.get("href")
        text = anchor.get_text(" ", strip=True)
        if href and text and href not in text:
            anchor.replace_with(f"{text} ({href})")

    for at_tag in soup.find_all("at"):
        mention = at_tag.get_text(" ", strip=True)
        if mention and not mention.startswith("@"):
            mention = f"@{mention}"
        at_tag.replace_with(mention)

    cleaned = soup.get_text(" ", strip=True)
    return " ".join(cleaned.split())


def adf_to_text(node: Any) -> str:
    """Recursively convert Atlassian Document Format (ADF) JSON to structured plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return str(node)

    node_type = node.get("type", "")
    content = node.get("content") or []

    if node_type == "text":
        return str(node.get("text", ""))
    if node_type == "hardBreak":
        return "\n"
    if node_type == "mention":
        attrs = node.get("attrs") or {}
        return str(attrs.get("text") or attrs.get("id") or "@mention")
    if node_type == "inlineCard":
        attrs = node.get("attrs") or {}
        return str(attrs.get("url") or "")

    children = [adf_to_text(child) for child in content]
    joined = "".join(c for c in children if c)

    if node_type == "heading":
        level = int((node.get("attrs") or {}).get("level", 1))
        prefix = "#" * max(1, min(level, 6))
        return f"{prefix} {joined.strip()}\n\n"
    if node_type == "paragraph":
        return f"{joined.strip()}\n\n" if joined.strip() else ""
    if node_type == "bulletList":
        items = [f"- {adf_to_text(c).strip()}" for c in content if adf_to_text(c).strip()]
        return "\n".join(items) + "\n\n" if items else ""
    if node_type == "orderedList":
        items = [
            f"{idx}. {adf_to_text(c).strip()}"
            for idx, c in enumerate(content, start=1)
            if adf_to_text(c).strip()
        ]
        return "\n".join(items) + "\n\n" if items else ""
    if node_type == "listItem":
        return " ".join(adf_to_text(c).strip() for c in content if adf_to_text(c).strip())
    if node_type == "codeBlock":
        return f"```\n{joined.strip()}\n```\n\n"
    if node_type == "doc":
        return joined.strip()

    return joined
