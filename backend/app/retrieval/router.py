"""Deterministic query intent routing and identifier extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

ISSUE_KEY_RE = re.compile(r"\b([A-Z]{2,10}-\d+)\b")

QueryRoute = Literal[
    "exact_jira_lookup",
    "exact_deployment_lookup",
    "temporal_delivery",
    "cross_source",
    "semantic",
    "keyword",
]

_EXACT_DEPLOYMENT_PATTERNS = (
    r"\bhas\s+[a-z]{2,10}-\d+\s+been\s+deployed\b",
    r"\b(?:staging|production)\s+deployment\s+status\b",
    r"\bdeployment\s+status\s+(?:of|for)\b",
)

_EXACT_STATUS_PATTERNS = (
    r"\bwhat is the (?:recorded |current )?status\b",
    r"\bstatus of [A-Z]{2,10}-\d+\b",
    r"\bwho is assigned to\b",
    r"\bassignee (?:of|for)\b",
    r"\bwhen is [A-Z]{2,10}-\d+ due\b",
    r"\bdue date (?:of|for)\b",
    r"\bhow many issues\b",
    r"\bwhich issues are\b",
)

_TEMPORAL_PATTERNS = (
    r"\bbetween\b.+\band\b",
    r"\bwhat changed\b",
    r"\bchangelog\b",
    r"\bhistory of\b",
    r"\btimeline\b",
)

_CROSS_SOURCE_HINTS = (
    "at risk",
    "risk",
    "blocker",
    "blocked",
    "release",
    "qa",
    "commit",
    "committed",
    "deploy",
    "deployed",
    "deployment",
    "production",
    "screenshot",
    "pdf",
    "docx",
    "client",
    "feedback",
    "attachment",
    "approval",
    "why is",
    "why did",
    "even though",
)


@dataclass(frozen=True)
class RoutedQuery:
    """Deterministic routing decision for a user question."""

    route: QueryRoute
    issue_keys: tuple[str, ...]
    bypass_retrieval: bool
    is_count_query: bool


def route_query(question: str) -> RoutedQuery:
    """Classify query intent deterministically without calling an LLM."""
    q_stripped = question.strip()
    q_lower = q_stripped.lower()
    issue_keys = tuple(dict.fromkeys(ISSUE_KEY_RE.findall(q_stripped)))

    is_count = any(
        re.search(pat, q_lower) for pat in (r"\bhow many issues\b", r"\bwhich issues are\b")
    )
    if is_count or (
        issue_keys and any(re.search(pat, q_lower) for pat in _EXACT_STATUS_PATTERNS)
    ):
        return RoutedQuery(
            route="exact_jira_lookup",
            issue_keys=issue_keys,
            bypass_retrieval=True,
            is_count_query=is_count,
        )

    if any(re.search(pat, q_lower) for pat in _EXACT_DEPLOYMENT_PATTERNS):
        return RoutedQuery(
            route="exact_deployment_lookup",
            issue_keys=issue_keys,
            bypass_retrieval=True,
            is_count_query=False,
        )

    if any(re.search(pat, q_lower) for pat in _TEMPORAL_PATTERNS):
        return RoutedQuery(
            route="temporal_delivery",
            issue_keys=issue_keys,
            bypass_retrieval=False,
            is_count_query=False,
        )

    if any(hint in q_lower for hint in _CROSS_SOURCE_HINTS):
        return RoutedQuery(
            route="cross_source",
            issue_keys=issue_keys,
            bypass_retrieval=False,
            is_count_query=False,
        )

    if issue_keys and len(q_stripped.split()) <= 4:
        return RoutedQuery(
            route="keyword",
            issue_keys=issue_keys,
            bypass_retrieval=False,
            is_count_query=False,
        )

    return RoutedQuery(
        route="semantic",
        issue_keys=issue_keys,
        bypass_retrieval=False,
        is_count_query=False,
    )
