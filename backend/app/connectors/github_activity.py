"""GitHub delivery activity tracking: commits, PRs, Actions runs, checks, and deployments."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import ConnectorError, request_with_retry
from app.normalization.parsers import parse_iso_datetime
from app.storage.ids import deterministic_record_id, sha256_text
from app.storage.models import (
    GitHubCheckRun,
    GitHubCommit,
    GitHubDeployment,
    GitHubPullRequest,
    GitHubWorkflowRun,
    SourceRecord,
    SourceRevision,
)
from app.storage.repository import tombstone_source_record
from app.storage.rls import set_rls_context

_ISSUE_KEY_RE = re.compile(r"\b[A-Z]{2,10}-\d{1,5}\b")


def _extract_issue_keys(*texts: str | None) -> list[str]:
    found: set[str] = set()
    for t in texts:
        if t:
            found.update(_ISSUE_KEY_RE.findall(t))
    return sorted(found)


@dataclass(frozen=True)
class GitHubActivityBundle:
    """Normalized bundle of GitHub delivery activity for one repository."""

    repository: str
    branch: str
    is_synthetic: bool
    commits: list[dict[str, Any]]
    pull_requests: list[dict[str, Any]]
    workflow_runs: list[dict[str, Any]]
    check_runs: list[dict[str, Any]]
    deployments: list[dict[str, Any]]


@dataclass(frozen=True)
class GitHubActivityIngestResult:
    """Summary of persisted GitHub activity records and force-push/deletion reconciliations."""

    commits_upserted: int
    prs_upserted: int
    workflows_upserted: int
    checks_upserted: int
    deployments_upserted: int
    reconciled_deleted: int


def load_github_activity_fixture(fixture_path: Path) -> GitHubActivityBundle:
    """Load deterministic synthetic GitHub delivery activity fixture."""
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    return GitHubActivityBundle(
        repository=str(data["repository"]),
        branch=str(data.get("branch", "main")),
        is_synthetic=bool(data.get("is_synthetic", False)),
        commits=list(data.get("commits", [])),
        pull_requests=list(data.get("pull_requests", [])),
        workflow_runs=list(data.get("workflow_runs", [])),
        check_runs=list(data.get("check_runs", [])),
        deployments=list(data.get("deployments", [])),
    )


def fetch_github_activity_live(
    *,
    repository: str,
    branch: str,
    token: str,
    base_url: str = "https://api.github.com",
    allowed_repositories: tuple[str, ...] | None = None,
    allowed_branches: tuple[str, ...] | None = None,
    allowed_environments: tuple[str, ...] | None = None,
    transport: httpx.BaseTransport | None = None,
    is_synthetic: bool = False,
) -> GitHubActivityBundle:
    """Read-only GitHub REST API fetch for commits, PRs, workflows, checks, and deployments."""
    if allowed_repositories and repository not in allowed_repositories:
        raise ConnectorError(f"Repository '{repository}' is outside allowlist")
    if allowed_branches and branch not in allowed_branches:
        raise ConnectorError(f"Branch '{branch}' is outside allowlist")
    if not token.strip():
        raise ConnectorError("GitHub read token is required for live activity sync")

    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token.strip()}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    base = base_url.rstrip("/")

    with httpx.Client(timeout=15.0, transport=transport) as client:

        def _get_paginated(path: str, params: dict[str, Any] | None = None) -> list[dict]:
            items: list[dict] = []
            page = 1
            while page <= 5:
                q = {**(params or {}), "per_page": 50, "page": page}
                resp = request_with_retry(
                    client, "GET", f"{base}{path}", headers=headers, params=q
                )
                if resp.status_code in {401, 403}:
                    raise ConnectorError(
                        f"GitHub authorization failed ({resp.status_code}) on {path}"
                    )
                if resp.status_code >= 400:
                    raise ConnectorError(f"GitHub API error {resp.status_code} on {path}")
                payload = resp.json()
                batch = (
                    payload
                    if isinstance(payload, list)
                    else payload.get("workflow_runs")
                    or payload.get("check_runs")
                    or []
                )
                items.extend(batch)
                if len(batch) < 50:
                    break
                page += 1
            return items

        raw_commits = _get_paginated(f"/repos/{repository}/commits", {"sha": branch})
        commits: list[dict[str, Any]] = []
        check_runs: list[dict[str, Any]] = []
        for c in raw_commits[:20]:
            sha = str(c.get("sha") or "")
            if not sha:
                continue
            detail_resp = request_with_retry(
                client, "GET", f"{base}/repos/{repository}/commits/{sha}", headers=headers
            )
            detail = detail_resp.json() if detail_resp.status_code == 200 else c
            files = [f.get("filename", "") for f in detail.get("files", []) if f.get("filename")]
            msg = str((c.get("commit") or {}).get("message") or "")
            author = str(
                ((c.get("commit") or {}).get("author") or {}).get("name")
                or (c.get("author") or {}).get("login")
                or "unknown"
            )
            committed_at = str(
                ((c.get("commit") or {}).get("author") or {}).get("date")
                or datetime.now(UTC).isoformat()
            )
            commits.append(
                {
                    "sha": sha,
                    "branch": branch,
                    "author": author,
                    "message": msg,
                    "changed_files": files,
                    "issue_keys": _extract_issue_keys(msg),
                    "source_url": c.get("html_url"),
                    "committed_at": committed_at,
                }
            )
            try:
                chk_rows = _get_paginated(f"/repos/{repository}/commits/{sha}/check-runs")
            except ConnectorError as exc:
                if "403" in str(exc):
                    chk_rows = []
                else:
                    raise
            for chk in chk_rows:
                check_runs.append(
                    {
                        "check_id": str(chk.get("id")),
                        "name": str(chk.get("name") or "check"),
                        "head_sha": sha,
                        "status": str(chk.get("status") or "unknown"),
                        "conclusion": str(chk.get("conclusion") or "unknown"),
                        "source_url": chk.get("html_url"),
                        "completed_at": chk.get("completed_at"),
                    }
                )
            st_resp = request_with_retry(
                client, "GET", f"{base}/repos/{repository}/commits/{sha}/status", headers=headers
            )
            if st_resp.status_code == 200:
                for st in st_resp.json().get("statuses", []):
                    check_runs.append(
                        {
                            "check_id": f"status-{st.get('id', st.get('context', 'ctx'))}",
                            "name": str(st.get("context") or "commit-status"),
                            "head_sha": sha,
                            "status": "completed",
                            "conclusion": str(st.get("state") or "unknown"),
                            "source_url": st.get("target_url"),
                            "completed_at": st.get("updated_at"),
                        }
                    )

        raw_prs = _get_paginated(
            f"/repos/{repository}/pulls", {"state": "all"}
        )
        pull_requests: list[dict[str, Any]] = []
        for pr in raw_prs[:20]:
            num = int(pr["number"])
            pr_files = [
                f.get("filename", "")
                for f in _get_paginated(f"/repos/{repository}/pulls/{num}/files")
                if f.get("filename")
            ]
            merged = bool(pr.get("merged_at"))
            title = str(pr.get("title") or "")
            pull_requests.append(
                {
                    "pr_number": num,
                    "title": title,
                    "state": str(pr.get("state") or "open"),
                    "merged": merged,
                    "review_status": "merged" if merged else str(pr.get("state") or "open"),
                    "head_sha": str((pr.get("head") or {}).get("sha") or ""),
                    "merge_commit_sha": pr.get("merge_commit_sha"),
                    "base_branch": str((pr.get("base") or {}).get("ref") or branch),
                    "author": str((pr.get("user") or {}).get("login") or "unknown"),
                    "changed_files": pr_files,
                    "issue_keys": _extract_issue_keys(title, pr.get("body")),
                    "source_url": pr.get("html_url"),
                    "updated_at": str(pr.get("updated_at") or datetime.now(UTC).isoformat()),
                }
            )

        raw_wfs = _get_paginated(
            f"/repos/{repository}/actions/runs", {"branch": branch}
        )
        workflow_runs = [
            {
                "run_id": str(w.get("id")),
                "workflow_name": str(w.get("name") or "workflow"),
                "head_branch": str(w.get("head_branch") or branch),
                "head_sha": str(w.get("head_sha") or ""),
                "status": str(w.get("status") or "unknown"),
                "conclusion": str(w.get("conclusion") or "unknown"),
                "source_url": w.get("html_url"),
                "updated_at": str(w.get("updated_at") or datetime.now(UTC).isoformat()),
            }
            for w in raw_wfs[:30]
        ]

        raw_deps = _get_paginated(f"/repos/{repository}/deployments")
        deployments: list[dict[str, Any]] = []
        for d in raw_deps[:20]:
            env = str(d.get("environment") or "unknown")
            if allowed_environments and env not in allowed_environments:
                continue
            dep_id = str(d.get("id"))
            statuses = _get_paginated(f"/repos/{repository}/deployments/{dep_id}/statuses")
            deployments.append(
                {
                    "deployment_id": dep_id,
                    "environment": env,
                    "sha": str(d.get("sha") or ""),
                    "creator": str((d.get("creator") or {}).get("login") or "unknown"),
                    "source_url": d.get("url"),
                    "updated_at": str(d.get("updated_at") or datetime.now(UTC).isoformat()),
                    "statuses": [
                        {
                            "state": str(st.get("state") or "Unverified"),
                            "description": str(st.get("description") or ""),
                            "created_at": str(st.get("created_at") or ""),
                        }
                        for st in statuses
                    ],
                }
            )

    return GitHubActivityBundle(
        repository=repository,
        branch=branch,
        is_synthetic=is_synthetic,
        commits=commits,
        pull_requests=pull_requests,
        workflow_runs=workflow_runs,
        check_runs=check_runs,
        deployments=deployments,
    )


def _upsert_source_record_and_revision(
    session: Session,
    *,
    workspace_id: str,
    access_scope_key: str,
    external_id: str,
    project_key: str,
    title: str,
    origin_url: str | None,
    normalized_text: str,
    raw_payload: dict[str, Any],
    event_time: datetime | None,
    is_synthetic: bool,
) -> SourceRecord:
    rec_id = deterministic_record_id(workspace_id, "github", external_id)
    rec = session.get(SourceRecord, rec_id)
    content_hash = sha256_text(normalized_text)
    now = datetime.now(UTC)

    raw_payload_with_prov = {"is_synthetic": is_synthetic, **raw_payload}
    if rec is None:
        rec = SourceRecord(
            id=rec_id,
            workspace_id=workspace_id,
            source_type="github",
            external_id=external_id,
            project_key=project_key,
            title=title[:512],
            origin_url=origin_url,
            access_scope_key=access_scope_key,
            is_deleted=False,
        )
        session.add(rec)
        session.flush()
        rev = SourceRevision(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            record_id=rec.id,
            revision_number=1,
            version_hash=content_hash,
            content_hash=content_hash,
            raw_payload=raw_payload_with_prov,
            normalized_text=normalized_text,
            event_time=event_time,
            ingested_at=now,
        )
        session.add(rev)
        session.flush()
        rec.current_revision_id = rev.id
    else:
        rec.is_deleted = False
        rec.title = title[:512]
        rec.origin_url = origin_url
        cur_rev = (
            session.get(SourceRevision, rec.current_revision_id)
            if rec.current_revision_id
            else None
        )
        if cur_rev is not None and cur_rev.content_hash == content_hash:
            if cur_rev.raw_payload.get("is_synthetic") is None:
                cur_rev.raw_payload = {**cur_rev.raw_payload, "is_synthetic": is_synthetic}
        if cur_rev is None or cur_rev.content_hash != content_hash:
            existing_rev = session.execute(
                select(SourceRevision).where(
                    SourceRevision.record_id == rec.id,
                    SourceRevision.version_hash == content_hash,
                )
            ).scalar_one_or_none()
            if existing_rev is not None:
                existing_rev.is_active = True
                existing_rev.is_tombstone = False
                if existing_rev.raw_payload.get("is_synthetic") is None:
                    existing_rev.raw_payload = {
                        **existing_rev.raw_payload,
                        "is_synthetic": is_synthetic,
                    }
                rec.current_revision_id = existing_rev.id
            else:
                next_num = (cur_rev.revision_number + 1) if cur_rev else 1
                rev = SourceRevision(
                    id=uuid.uuid4(),
                    workspace_id=workspace_id,
                    record_id=rec.id,
                    revision_number=next_num,
                    version_hash=content_hash,
                    content_hash=content_hash,
                    raw_payload=raw_payload_with_prov,
                    normalized_text=normalized_text,
                    event_time=event_time,
                    ingested_at=now,
                )
                session.add(rev)
                session.flush()
                rec.current_revision_id = rev.id
    return rec


def persist_github_activity_bundle(
    session_factory: sessionmaker[Session],
    *,
    workspace_id: str,
    scope_keys: tuple[str, ...],
    access_scope_key: str,
    bundle: GitHubActivityBundle,
    project_key: str = "PAY",
) -> GitHubActivityIngestResult:
    """Persist commits, PRs, workflows, checks, and deployments atomically under RLS."""
    if access_scope_key not in scope_keys:
        raise ConnectorError(f"Scope '{access_scope_key}' outside authorized scopes")

    with session_factory() as session:
        with session.begin():
            set_rls_context(session, workspace_id, scope_keys)
            seen_commit_shas: set[str] = set()
            seen_activity_external_ids: set[str] = set()
            c_cnt = pr_cnt = wf_cnt = chk_cnt = dep_cnt = 0

            for c in bundle.commits:
                sha = str(c["sha"])
                seen_commit_shas.add(sha)
                seen_activity_external_ids.add(f"gh-commit:{bundle.repository}:{sha}")
                committed_at = parse_iso_datetime(c.get("committed_at")) or datetime.now(UTC)
                files = list(c.get("changed_files") or [])
                keys = list(c.get("issue_keys") or _extract_issue_keys(c.get("message")))
                norm_text = (
                    f"GitHub Commit {sha[:8]} in {bundle.repository} ({bundle.branch})\n"
                    f"Author: {c['author']} | Date: {committed_at.isoformat()}\n"
                    f"Message: {c['message']}\n"
                    f"Issue Keys: {', '.join(keys) if keys else 'none'}\n"
                    f"Changed Files: {', '.join(files) if files else 'none'}"
                )
                rec = _upsert_source_record_and_revision(
                    session,
                    workspace_id=workspace_id,
                    access_scope_key=access_scope_key,
                    external_id=f"gh-commit:{bundle.repository}:{sha}",
                    project_key=project_key,
                    title=f"Commit {sha[:8]}: {str(c['message']).splitlines()[0][:80]}",
                    origin_url=c.get("source_url"),
                    normalized_text=norm_text,
                    raw_payload={"record_subtype": "github_commit", **c},
                    event_time=committed_at,
                    is_synthetic=bundle.is_synthetic,
                )
                row = session.execute(
                    select(GitHubCommit).where(
                        GitHubCommit.workspace_id == workspace_id,
                        GitHubCommit.repository == bundle.repository,
                        GitHubCommit.sha == sha,
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = GitHubCommit(
                        id=uuid.uuid4(),
                        workspace_id=workspace_id,
                        record_id=rec.id,
                        repository=bundle.repository,
                        branch=str(c.get("branch") or bundle.branch),
                        sha=sha,
                        author=str(c["author"]),
                        message=str(c["message"]),
                        changed_files=files,
                        issue_keys=keys,
                        source_url=c.get("source_url"),
                        access_scope_key=access_scope_key,
                        is_deleted=False,
                        committed_at=committed_at,
                    )
                    session.add(row)
                else:
                    row.is_deleted = False
                    row.changed_files = files
                    row.issue_keys = keys
                c_cnt += 1

            # Reconcile force-pushed / deleted commits on same branch
            reconciled = 0
            existing_commits = (
                session.execute(
                    select(GitHubCommit).where(
                        GitHubCommit.workspace_id == workspace_id,
                        GitHubCommit.repository == bundle.repository,
                        GitHubCommit.branch == bundle.branch,
                        GitHubCommit.is_deleted.is_(False),
                    )
                )
                .scalars()
                .all()
            )
            for ec in existing_commits:
                if ec.sha not in seen_commit_shas:
                    ec.is_deleted = True
                    sr = session.get(SourceRecord, ec.record_id)
                    if sr is not None:
                        tombstone_source_record(
                            session, workspace_id=workspace_id, record_id=sr.id
                        )
                    reconciled += 1

            for pr in bundle.pull_requests:
                num = int(pr["pr_number"])
                seen_activity_external_ids.add(f"gh-pr:{bundle.repository}:{num}")
                upd = parse_iso_datetime(pr.get("updated_at")) or datetime.now(UTC)
                files = list(pr.get("changed_files") or [])
                keys = list(pr.get("issue_keys") or _extract_issue_keys(pr.get("title")))
                merged = bool(pr.get("merged"))
                norm_text = (
                    f"GitHub Pull Request #{num} in {bundle.repository}: {pr['title']}\n"
                    f"State: {pr['state']} | Merged: {merged} | Review: {pr.get('review_status')}\n"
                    f"Author: {pr['author']} | Head SHA: {pr['head_sha']}\n"
                    f"Note: PR merge status does not verify production deployment.\n"
                    f"Changed Files: {', '.join(files) if files else 'none'}"
                )
                rec = _upsert_source_record_and_revision(
                    session,
                    workspace_id=workspace_id,
                    access_scope_key=access_scope_key,
                    external_id=f"gh-pr:{bundle.repository}:{num}",
                    project_key=project_key,
                    title=f"PR #{num}: {pr['title']}",
                    origin_url=pr.get("source_url"),
                    normalized_text=norm_text,
                    raw_payload={"record_subtype": "github_pr", **pr},
                    event_time=upd,
                    is_synthetic=bundle.is_synthetic,
                )
                row = session.execute(
                    select(GitHubPullRequest).where(
                        GitHubPullRequest.workspace_id == workspace_id,
                        GitHubPullRequest.repository == bundle.repository,
                        GitHubPullRequest.pr_number == num,
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = GitHubPullRequest(
                        id=uuid.uuid4(),
                        workspace_id=workspace_id,
                        record_id=rec.id,
                        repository=bundle.repository,
                        pr_number=num,
                        title=str(pr["title"]),
                        state=str(pr["state"]),
                        merged=merged,
                        review_status=str(pr.get("review_status") or "pending"),
                        head_sha=str(pr["head_sha"]),
                        merge_commit_sha=pr.get("merge_commit_sha"),
                        base_branch=str(pr.get("base_branch") or bundle.branch),
                        author=str(pr["author"]),
                        changed_files=files,
                        issue_keys=keys,
                        source_url=pr.get("source_url"),
                        access_scope_key=access_scope_key,
                        updated_at=upd,
                    )
                    session.add(row)
                else:
                    row.state = str(pr["state"])
                    row.merged = merged
                    row.review_status = str(pr.get("review_status") or "pending")
                    row.head_sha = str(pr["head_sha"])
                    row.merge_commit_sha = pr.get("merge_commit_sha")
                    row.changed_files = files
                    row.updated_at = upd
                pr_cnt += 1

            for wf in bundle.workflow_runs:
                rid = str(wf["run_id"])
                seen_activity_external_ids.add(f"gh-wf:{bundle.repository}:{rid}")
                upd = parse_iso_datetime(wf.get("updated_at")) or datetime.now(UTC)
                norm_text = (
                    f"GitHub Actions Workflow '{wf['workflow_name']}' (run {rid}) "
                    f"in {bundle.repository}\n"
                    f"Branch: {wf['head_branch']} | Commit SHA: {wf['head_sha']}\n"
                    f"Status: {wf['status']} | Conclusion: {wf['conclusion']}\n"
                    f"Note: Build/workflow conclusion is distinct from deployment status."
                )
                rec = _upsert_source_record_and_revision(
                    session,
                    workspace_id=workspace_id,
                    access_scope_key=access_scope_key,
                    external_id=f"gh-wf:{bundle.repository}:{rid}",
                    project_key=project_key,
                    title=f"Workflow {wf['workflow_name']} ({wf['conclusion']})",
                    origin_url=wf.get("source_url"),
                    normalized_text=norm_text,
                    raw_payload={"record_subtype": "github_workflow", **wf},
                    event_time=upd,
                    is_synthetic=bundle.is_synthetic,
                )
                row = session.execute(
                    select(GitHubWorkflowRun).where(
                        GitHubWorkflowRun.workspace_id == workspace_id,
                        GitHubWorkflowRun.repository == bundle.repository,
                        GitHubWorkflowRun.run_id == rid,
                    )
                ).scalar_one_or_none()
                if row is None:
                    session.add(
                        GitHubWorkflowRun(
                            id=uuid.uuid4(),
                            workspace_id=workspace_id,
                            record_id=rec.id,
                            repository=bundle.repository,
                            run_id=rid,
                            workflow_name=str(wf["workflow_name"]),
                            head_branch=str(wf["head_branch"]),
                            head_sha=str(wf["head_sha"]),
                            status=str(wf["status"]),
                            conclusion=str(wf["conclusion"]),
                            source_url=wf.get("source_url"),
                            access_scope_key=access_scope_key,
                            updated_at=upd,
                        )
                    )
                else:
                    row.status = str(wf["status"])
                    row.conclusion = str(wf["conclusion"])
                    row.updated_at = upd
                wf_cnt += 1

            for chk in bundle.check_runs:
                cid = str(chk["check_id"])
                seen_activity_external_ids.add(f"gh-check:{bundle.repository}:{cid}")
                comp = parse_iso_datetime(chk.get("completed_at"))
                norm_text = (
                    f"GitHub Check Run '{chk['name']}' (id {cid}) in {bundle.repository}\n"
                    f"Commit SHA: {chk['head_sha']} | Status: {chk['status']} | "
                    f"Conclusion: {chk['conclusion']}"
                )
                rec = _upsert_source_record_and_revision(
                    session,
                    workspace_id=workspace_id,
                    access_scope_key=access_scope_key,
                    external_id=f"gh-check:{bundle.repository}:{cid}",
                    project_key=project_key,
                    title=f"Check {chk['name']} ({chk['conclusion']})",
                    origin_url=chk.get("source_url"),
                    normalized_text=norm_text,
                    raw_payload={"record_subtype": "github_check", **chk},
                    event_time=comp,
                    is_synthetic=bundle.is_synthetic,
                )
                row = session.execute(
                    select(GitHubCheckRun).where(
                        GitHubCheckRun.workspace_id == workspace_id,
                        GitHubCheckRun.repository == bundle.repository,
                        GitHubCheckRun.check_id == cid,
                    )
                ).scalar_one_or_none()
                if row is None:
                    session.add(
                        GitHubCheckRun(
                            id=uuid.uuid4(),
                            workspace_id=workspace_id,
                            record_id=rec.id,
                            repository=bundle.repository,
                            check_id=cid,
                            name=str(chk["name"]),
                            head_sha=str(chk["head_sha"]),
                            status=str(chk["status"]),
                            conclusion=str(chk["conclusion"]),
                            source_url=chk.get("source_url"),
                            access_scope_key=access_scope_key,
                            completed_at=comp,
                        )
                    )
                else:
                    row.status = str(chk["status"])
                    row.conclusion = str(chk["conclusion"])
                    row.completed_at = comp
                chk_cnt += 1

            for dep in bundle.deployments:
                did = str(dep["deployment_id"])
                seen_activity_external_ids.add(f"gh-deploy:{bundle.repository}:{did}")
                env = str(dep["environment"])
                sha = str(dep["sha"])
                upd = parse_iso_datetime(dep.get("updated_at")) or datetime.now(UTC)
                statuses = list(dep.get("statuses") or [])
                current_status = str(statuses[-1]["state"]) if statuses else "Unverified"
                hist_str = "; ".join(
                    f"{s.get('created_at', '')}: {s.get('state')} ({s.get('description', '')})"
                    for s in statuses
                )
                norm_text = (
                    f"GitHub Deployment {did} to environment '{env}' in {bundle.repository}\n"
                    f"Commit SHA: {sha} | Current Status: {current_status}\n"
                    f"History: {hist_str or 'No deployment status events recorded (Unverified)'}"
                )
                rec = _upsert_source_record_and_revision(
                    session,
                    workspace_id=workspace_id,
                    access_scope_key=access_scope_key,
                    external_id=f"gh-deploy:{bundle.repository}:{did}",
                    project_key=project_key,
                    title=f"Deployment {env} ({current_status}) @ {sha[:8]}",
                    origin_url=dep.get("source_url"),
                    normalized_text=norm_text,
                    raw_payload={"record_subtype": "github_deployment", **dep},
                    event_time=upd,
                    is_synthetic=bundle.is_synthetic,
                )
                row = session.execute(
                    select(GitHubDeployment).where(
                        GitHubDeployment.workspace_id == workspace_id,
                        GitHubDeployment.repository == bundle.repository,
                        GitHubDeployment.deployment_id == did,
                    )
                ).scalar_one_or_none()
                if row is None:
                    session.add(
                        GitHubDeployment(
                            id=uuid.uuid4(),
                            workspace_id=workspace_id,
                            record_id=rec.id,
                            repository=bundle.repository,
                            deployment_id=did,
                            environment=env,
                            sha=sha,
                            current_status=current_status,
                            status_history=statuses,
                            creator=str(dep.get("creator") or "unknown"),
                            source_url=dep.get("source_url"),
                            access_scope_key=access_scope_key,
                            updated_at=upd,
                        )
                    )
                else:
                    row.current_status = current_status
                    row.status_history = statuses
                    row.updated_at = upd
                dep_cnt += 1

            # Reconcile stale activity SourceRecords & Chunks (e.g., old fixture rows)
            stale_activity_records = (
                session.execute(
                    select(SourceRecord).where(
                        SourceRecord.workspace_id == workspace_id,
                        SourceRecord.is_deleted.is_(False),
                        or_(
                            SourceRecord.external_id.like("gh-commit:%"),
                            SourceRecord.external_id.like("gh-pr:%"),
                            SourceRecord.external_id.like("gh-wf:%"),
                            SourceRecord.external_id.like("gh-check:%"),
                            SourceRecord.external_id.like("gh-deploy:%"),
                        ),
                    )
                )
                .scalars()
                .all()
            )
            for sr in stale_activity_records:
                if sr.external_id not in seen_activity_external_ids:
                    tombstone_source_record(
                        session, workspace_id=workspace_id, record_id=sr.id
                    )

            return GitHubActivityIngestResult(
                commits_upserted=c_cnt,
                prs_upserted=pr_cnt,
                workflows_upserted=wf_cnt,
                checks_upserted=chk_cnt,
                deployments_upserted=dep_cnt,
                reconciled_deleted=reconciled,
            )


def resolve_deployment_status(
    session: Session,
    *,
    workspace_id: str,
    repository: str,
    environment: str,
    sha: str | None = None,
) -> dict[str, Any]:
    """Return environment deployment status correlated by SHA, or 'Unverified' if absent."""
    stmt = select(GitHubDeployment).where(
        GitHubDeployment.workspace_id == workspace_id,
        GitHubDeployment.repository == repository,
        GitHubDeployment.environment == environment,
    )
    if sha:
        stmt = stmt.where(GitHubDeployment.sha == sha)
    stmt = stmt.order_by(GitHubDeployment.updated_at.desc()).limit(1)
    row = session.execute(stmt).scalar_one_or_none()
    if row is None or not row.status_history:
        return {
            "repository": repository,
            "environment": environment,
            "sha": sha,
            "current_status": "Unverified",
            "status_history": [],
            "source_url": row.source_url if row else None,
        }
    return {
        "repository": repository,
        "environment": environment,
        "sha": row.sha,
        "current_status": row.current_status,
        "status_history": list(row.status_history),
        "source_url": row.source_url,
    }
