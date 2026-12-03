"""Source-aware GitHub Markdown chunker using markdown-it-py AST + recursive split."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from markdown_it import MarkdownIt

from app.chunking.common import ChunkCandidate, build_candidate, recursive_token_split
from app.chunking.token_budget import DualTokenizerBudgeter

_MD = MarkdownIt("commonmark").enable("table")


@dataclass
class _MarkdownSection:
    heading_path: str
    line_start: int
    line_end: int
    blocks: list[tuple[int, int, str]]  # (line_start, line_end, raw_block_text)


def _extract_sections(markdown_text: str) -> list[_MarkdownSection]:
    """Parse Markdown into heading-scoped sections preserving original 1-based line spans."""
    lines = markdown_text.splitlines()
    if not lines:
        return []

    tokens = _MD.parse(markdown_text)
    heading_stack: list[tuple[int, str]] = []
    sections: list[_MarkdownSection] = []
    current = _MarkdownSection(heading_path="Document Root", line_start=1, line_end=1, blocks=[])

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open" and tok.map:
            level = int(tok.tag[1:]) if tok.tag.startswith("h") else 1
            inline_tok = tokens[i + 1] if i + 1 < len(tokens) else None
            heading_text = inline_tok.content.strip() if inline_tok else ""
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, heading_text))
            path = " > ".join(h[1] for h in heading_stack)

            if current.blocks:
                sections.append(current)
            start_line = tok.map[0] + 1
            end_line = tok.map[1]
            block_text = "\n".join(lines[tok.map[0] : tok.map[1]]).strip()
            current = _MarkdownSection(
                heading_path=path,
                line_start=start_line,
                line_end=end_line,
                blocks=[(start_line, end_line, block_text)] if block_text else [],
            )
            i += 3  # heading_open, inline, heading_close
            continue

        # Top-level block tokens with source map
        if tok.level == 0 and tok.map is not None:
            start_line = tok.map[0] + 1
            end_line = tok.map[1]
            block_text = "\n".join(lines[tok.map[0] : tok.map[1]]).strip()
            if block_text:
                current.blocks.append((start_line, end_line, block_text))
                current.line_end = max(current.line_end, end_line)
            # Advance past matching close token if nesting > 0
            if tok.nesting == 1:
                depth = 1
                i += 1
                while i < len(tokens) and depth > 0:
                    depth += tokens[i].nesting
                    i += 1
                continue
        i += 1

    if current.blocks:
        sections.append(current)
    return sections


def chunk_github_markdown(
    *,
    workspace_id: str,
    project_key: str,
    record_id: uuid.UUID,
    revision_id: uuid.UUID,
    access_scope_key: str,
    raw_payload: dict[str, Any],
    normalized_text: str,
    budgeter: DualTokenizerBudgeter,
    is_synthetic: bool = True,
    event_time: datetime | None = None,
    target_tokens: int = 300,
    overlap_tokens: int = 40,
) -> list[ChunkCandidate]:
    """Chunk a GitHub Markdown record into parent + structural/recursive child chunks."""
    repo = str(raw_payload.get("repository") or f"sarathi-demo/{workspace_id}")
    file_path = str(raw_payload.get("file_path") or "unknown.md")
    revision = str(raw_payload.get("revision") or str(revision_id)[:12])
    raw_md = str(raw_payload.get("raw_markdown") or normalized_text)

    sections = _extract_sections(raw_md)
    total_lines = len(raw_md.splitlines()) or 1

    parent_prefix = (
        f"[Source: GitHub | Repo: {repo} | Path: {file_path} | "
        f"Rev: {revision} | Full Document]"
    )
    parent = build_candidate(
        workspace_id=workspace_id,
        project_key=project_key,
        source_type="github",
        record_id=record_id,
        revision_id=revision_id,
        parent_chunk_id=None,
        chunk_type="document_parent",
        chunk_index=0,
        technique="github_markdown_parent",
        raw_text=raw_md,
        prefix=parent_prefix,
        source_locator={
            "repository": repo,
            "file_path": file_path,
            "revision": revision,
            "line_start": 1,
            "line_end": total_lines,
        },
        access_scope_key=access_scope_key,
        budgeter=budgeter,
        is_parent=True,
        is_synthetic=is_synthetic,
        event_time=event_time,
    )

    results: list[ChunkCandidate] = [parent]
    child_idx = 0

    for sec in sections:
        sec_text = "\n\n".join(b[2] for b in sec.blocks).strip()
        if not sec_text:
            continue
        prefix = (
            f"[Source: GitHub | Repo: {repo} | Project: {project_key} | "
            f"Path: {file_path} | Section: {sec.heading_path} | "
            f"Lines: {sec.line_start}-{sec.line_end}]"
        )
        pieces = recursive_token_split(
            sec_text,
            prefix=prefix,
            budgeter=budgeter,
            target_tokens=target_tokens,
            overlap_tokens=overlap_tokens,
        )
        technique = (
            "markdown_structural"
            if len(pieces) == 1
            else "markdown_structural_recursive"
        )
        for piece in pieces:
            child_idx += 1
            results.append(
                build_candidate(
                    workspace_id=workspace_id,
                    project_key=project_key,
                    source_type="github",
                    record_id=record_id,
                    revision_id=revision_id,
                    parent_chunk_id=parent.id,
                    chunk_type=(
                        "requirement"
                        if "release" in file_path or "qa" in file_path
                        else "doc_section"
                    ),
                    chunk_index=child_idx,
                    technique=technique,
                    raw_text=piece,
                    prefix=prefix,
                    source_locator={
                        "repository": repo,
                        "file_path": file_path,
                        "revision": revision,
                        "heading_path": sec.heading_path,
                        "line_start": sec.line_start,
                        "line_end": sec.line_end,
                    },
                    access_scope_key=access_scope_key,
                    budgeter=budgeter,
                    is_parent=False,
                    is_synthetic=is_synthetic,
                    event_time=event_time,
                )
            )

    return results
