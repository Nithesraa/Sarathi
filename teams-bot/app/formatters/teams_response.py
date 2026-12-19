"""Plain-text and Adaptive Card formatters for validated Sarathi RAG answers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from microsoft_teams.cards import AdaptiveCard, TextBlock


def _safe_external_url(raw_url: str | None) -> str | None:
    """Allow only non-localhost http(s) URLs; never expose internal 127.0.0.1 URLs."""
    if not raw_url or not raw_url.strip():
        return None
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    if host in {"127.0.0.1", "localhost", "::1"}:
        return None
    return raw_url.strip()


def _format_citation_line(cit: dict[str, Any]) -> str:
    cid = cit.get("id", "E?")
    src = str(cit.get("source_type", "source")).capitalize()
    title = cit.get("title", "Untitled")
    loc = cit.get("source_locator") or {}

    detail_parts: list[str] = []
    if isinstance(loc.get("path"), str):
        detail_parts.append(loc["path"])
    if isinstance(loc.get("issue_key"), str):
        detail_parts.append(loc["issue_key"])
    if isinstance(loc.get("sha"), str):
        detail_parts.append(f"sha:{loc['sha'][:8]}")
    if isinstance(loc.get("environment"), str):
        status_str = loc.get("current_status") or "Unverified"
        detail_parts.append(f"{loc['environment']}:{status_str}")
    if isinstance(loc.get("filename"), str):
        page_str = f" p.{loc['page_number']}" if isinstance(loc.get("page_number"), int) else ""
        detail_parts.append(f"{loc['filename']}{page_str}")
    if isinstance(loc.get("author_role"), str) and isinstance(loc.get("comment_id"), str):
        detail_parts.append(f"comment:{loc['comment_id']} ({loc['author_role']})")
    if isinstance(loc.get("channel"), str):
        detail_parts.append(loc["channel"])
    elif isinstance(loc.get("conversation_id"), str):
        detail_parts.append(loc["conversation_id"])

    safe_url = _safe_external_url(cit.get("origin_url"))
    ref = f" ({', '.join(detail_parts)})" if detail_parts else ""
    url_part = f" — {safe_url}" if safe_url else ""
    return f"[{cid}] {src}: {title}{ref}{url_part}"


def format_error_reply(error_message: str) -> tuple[str, AdaptiveCard]:
    """Format a safe user-facing error reply without internal tracebacks or secrets."""
    card = AdaptiveCard.model_validate(
        {
            "type": "AdaptiveCard",
            "version": "1.5",
            "body": [
                TextBlock(
                    text="Sarathi · Synthetic Demo Pilot",
                    weight="Bolder",
                    size="Small",
                    color="Accent",
                ).model_dump(by_alias=True, exclude_none=True),
                TextBlock(
                    text=error_message,
                    wrap=True,
                ).model_dump(by_alias=True, exclude_none=True),
            ],
        }
    )
    return error_message, card


def format_rag_reply(payload: dict[str, Any]) -> tuple[str, AdaptiveCard]:
    """Build plain-text fallback and schema-validated Adaptive Card from RAG output."""
    status_val = str(payload.get("status", "answered"))
    route_val = str(payload.get("route", "hybrid"))
    claims: list[dict[str, Any]] = payload.get("claims") or []
    citations: list[dict[str, Any]] = payload.get("citations") or []
    limitations: list[str] = payload.get("limitations") or []
    actions: list[str] = payload.get("proposed_actions") or []

    status_messages = {
        "insufficient_evidence": "Insufficient authorized evidence to answer this question.",
        "evidence_changed": (
            "Authorization or source revisions changed during processing; answer withheld."
        ),
        "blocked_provenance": "Request blocked by synthetic-only provenance guard.",
        "provider_unavailable": "LLM provider is currently unavailable.",
        "quota_exhausted": "Gemini free-tier quota or rate limit reached. Please retry shortly.",
        "generation_failed": "Generation failed validation; please retry.",
    }

    lines: list[str] = ["[Synthetic Demo Pilot]"]
    blocks: list[dict[str, Any]] = [
        TextBlock(
            text="Sarathi · Synthetic Demo Pilot",
            weight="Bolder",
            size="Small",
            color="Accent",
        ).model_dump(by_alias=True, exclude_none=True)
    ]

    if route_val == "exact_jira_lookup":
        blocks.append(
            TextBlock(
                text="Route: Exact SQL Lookup (LLM bypassed)",
                isSubtle=True,
                size="Small",
                wrap=True,
            ).model_dump(by_alias=True, exclude_none=True)
        )
        lines.append("Route: Exact SQL Lookup (LLM bypassed)")

    if status_val != "answered":
        msg = status_messages.get(status_val, "Unable to answer with authorized evidence.")
        lines.append(msg)
        blocks.append(
            TextBlock(text=msg, weight="Bolder", wrap=True).model_dump(
                by_alias=True, exclude_none=True
            )
        )

    section_defs = [
        ("Recorded Facts", [c for c in claims if c.get("kind") == "fact"]),
        ("Reported Statements", [c for c in claims if c.get("kind") == "reported"]),
        ("Inferred Delivery Risks", [c for c in claims if c.get("kind") == "inference"]),
    ]
    for title, items in section_defs:
        if not items:
            continue
        lines.append(f"\n{title}:")
        blocks.append(
            TextBlock(text=title, weight="Bolder", spacing="Medium").model_dump(
                by_alias=True, exclude_none=True
            )
        )
        for item in items:
            eids = item.get("evidence_ids") or []
            suffix = f" [{', '.join(eids)}]" if eids else ""
            bullet = f"• {item.get('text', '')}{suffix}"
            lines.append(bullet)
            blocks.append(
                TextBlock(text=bullet, wrap=True).model_dump(
                    by_alias=True, exclude_none=True
                )
            )

    if actions:
        lines.append("\nProposed Human Actions (Advisory Only):")
        blocks.append(
            TextBlock(
                text="Proposed Human Actions (Advisory Only)",
                weight="Bolder",
                spacing="Medium",
            ).model_dump(by_alias=True, exclude_none=True)
        )
        for act in actions:
            bullet = f"• {act}"
            lines.append(bullet)
            blocks.append(
                TextBlock(text=bullet, wrap=True).model_dump(
                    by_alias=True, exclude_none=True
                )
            )

    if limitations:
        lim_text = "Limitations: " + " ".join(limitations)
        lines.append(f"\n{lim_text}")
        blocks.append(
            TextBlock(text=lim_text, isSubtle=True, wrap=True, spacing="Medium").model_dump(
                by_alias=True, exclude_none=True
            )
        )

    if citations:
        lines.append("\nCitations:")
        blocks.append(
            TextBlock(text="Sources & Citations", weight="Bolder", spacing="Medium").model_dump(
                by_alias=True, exclude_none=True
            )
        )
        for cit in citations:
            cline = _format_citation_line(cit)
            lines.append(cline)
            blocks.append(
                TextBlock(text=cline, size="Small", wrap=True).model_dump(
                    by_alias=True, exclude_none=True
                )
            )

    card = AdaptiveCard.model_validate(
        {
            "type": "AdaptiveCard",
            "version": "1.5",
            "body": blocks,
        }
    )
    return "\n".join(lines), card
