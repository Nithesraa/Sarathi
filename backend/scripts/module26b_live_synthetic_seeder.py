"""Module 26B Preflight, Secret Scan, and Idempotent Live Synthetic Seeding Dry-Run."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
ATT_DIR = ROOT / "fixtures" / "jira" / "demo-payment" / "attachments"
MAPPING_PATH = ROOT / "fixtures" / "jira" / "demo-payment" / "live_issue_mapping.json"

_SECRET_RE = re.compile(
    r"(?:AIza[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|github_pat_[0-9A-Za-z_]{20,}|"
    r"ATATT[0-9A-Za-z_-]{15,}|Bearer\s+\S{15,})"
)


def scan_synthetic_fixtures() -> list[dict[str, Any]]:
    """Verify all synthetic attachment fixtures are free from secrets and compute SHA-256."""
    results: list[dict[str, Any]] = []
    for path in sorted(ATT_DIR.iterdir()):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        text_sample = raw.decode("utf-8", errors="ignore")
        if _SECRET_RE.search(text_sample):
            raise RuntimeError(f"Secret-like pattern detected in {path.name}")
        results.append(
            {
                "filename": path.name,
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
    return results


def run_preflight() -> dict[str, Any]:
    """Run read-only GitHub and Jira API checks without printing any credentials."""
    load_dotenv(ROOT / ".env")
    gh_read = os.environ.get("GITHUB_READ_TOKEN", "").strip()
    gh_seed = os.environ.get("GITHUB_SEED_TOKEN", "").strip()
    jr_read = os.environ.get("JIRA_READ_TOKEN", "").strip()
    jr_seed = os.environ.get("JIRA_SEED_TOKEN", "").strip()
    jr_email = os.environ.get("JIRA_USER_EMAIL", "").strip()
    jr_cloud = os.environ.get("JIRA_CLOUD_ID", "").strip()

    repo = "Nithesraa/sarathi-payment-demo"
    gh_hdr = {
        "Authorization": f"Bearer {gh_read}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    gh_status: dict[str, Any] = {}
    with httpx.Client(timeout=15.0) as client:
        r_cmt = client.get(
            f"https://api.github.com/repos/{repo}/commits",
            params={"sha": "main", "per_page": 1},
            headers=gh_hdr,
        )
        head_sha = (
            r_cmt.json()[0]["sha"] if r_cmt.status_code == 200 and r_cmt.json() else "HEAD"
        )
        gh_status["commits"] = r_cmt.status_code
        gh_status["head_sha_prefix"] = head_sha[:12] if head_sha != "HEAD" else "n/a"
        gh_status["pulls"] = client.get(
            f"https://api.github.com/repos/{repo}/pulls",
            params={"state": "all", "per_page": 1},
            headers=gh_hdr,
        ).status_code
        gh_status["actions_runs"] = client.get(
            f"https://api.github.com/repos/{repo}/actions/runs",
            params={"per_page": 1},
            headers=gh_hdr,
        ).status_code
        gh_status["check_runs"] = client.get(
            f"https://api.github.com/repos/{repo}/commits/{head_sha}/check-runs",
            headers=gh_hdr,
        ).status_code
        gh_status["commit_status"] = client.get(
            f"https://api.github.com/repos/{repo}/commits/{head_sha}/status",
            headers=gh_hdr,
        ).status_code
        r_dep = client.get(
            f"https://api.github.com/repos/{repo}/deployments",
            params={"per_page": 1},
            headers=gh_hdr,
        )
        gh_status["deployments"] = r_dep.status_code
        if r_dep.status_code == 200 and r_dep.json():
            did = r_dep.json()[0]["id"]
            gh_status["deployment_statuses"] = client.get(
                f"https://api.github.com/repos/{repo}/deployments/{did}/statuses",
                headers=gh_hdr,
            ).status_code
        else:
            gh_status["deployment_statuses"] = "n/a (0 existing deployments)"

        j_hdr = {
            "Authorization": "Basic "
            + base64.b64encode(f"{jr_email}:{jr_read}".encode()).decode(),
            "Accept": "application/json",
        }
        j_base = f"https://api.atlassian.com/ex/jira/{jr_cloud}"
        r_proj = client.get(f"{j_base}/rest/api/3/project/PAY", headers=j_hdr)
        r_jql = client.get(
            f"{j_base}/rest/api/3/search/jql",
            params={"jql": "project = PAY ORDER BY key ASC", "maxResults": 10, "fields": "summary"},
            headers=j_hdr,
        )
        r_jcmt = client.get(f"{j_base}/rest/api/3/issue/PAY-1/comment", headers=j_hdr)

    return {
        "tokens_present": {
            "GITHUB_READ_TOKEN": bool(gh_read),
            "GITHUB_SEED_TOKEN": bool(gh_seed),
            "JIRA_READ_TOKEN": bool(jr_read),
            "JIRA_SEED_TOKEN": bool(jr_seed),
        },
        "github_read_preflight": gh_status,
        "jira_read_preflight": {
            "project_PAY": r_proj.status_code,
            "search_jql": r_jql.status_code,
            "issue_count": len(r_jql.json().get("issues", []))
            if r_jql.status_code == 200
            else 0,
            "pay1_comments": r_jcmt.status_code,
            "pay1_comment_total": r_jcmt.json().get("total")
            if r_jcmt.status_code == 200
            else None,
        },
    }


def build_dry_run_plan() -> dict[str, Any]:
    """Build deterministic dry-run plan for Phase 2 approval."""
    mapping = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
    pay104 = mapping["mappings"]["PAY-104"]
    fixtures = scan_synthetic_fixtures()
    return {
        "mode": "DRY_RUN_ONLY",
        "github_plan": {
            "repository": "Nithesraa/sarathi-payment-demo",
            "base_branch": "main",
            "pilot_branch": "pilot/pay-104-activity",
            "operations": [
                "Create branch pilot/pay-104-activity from main",
                "Commit synthetic retry implementation stub referencing PAY-104 (PAY-1)",
                (
                    "Commit synthetic workflow .github/workflows/sarathi-synthetic-ci.yml "
                    "(pass + fail test jobs)"
                ),
                "Open and review/merge synthetic Pull Request targeting main",
                (
                    "Create simulated GitHub Deployment for staging -> status 'success' "
                    "(no real infra)"
                ),
                (
                    "Create simulated GitHub Deployment for production -> status 'failure' "
                    "(no real infra)"
                ),
            ],
            "required_read_permissions": [
                "Contents: Read-only",
                "Metadata: Read-only",
                "Pull requests: Read-only",
                "Actions: Read-only",
                "Checks: Read-only",
                "Commit statuses: Read-only",
                "Deployments: Read-only",
            ],
            "required_temporary_seed_permissions": [
                "Contents: Read and write",
                "Pull requests: Read and write",
                "Workflows: Read and write (if pushing .github/workflows/*)",
                "Deployments: Read and write",
            ],
            "estimated_cost": "$0 (GitHub Free Actions minutes / APIs; zero cloud deployments)",
        },
        "jira_plan": {
            "site": mapping["jira_base_url"],
            "project_key": "PAY",
            "target_issue_key": pay104["live_key"],
            "fixture_alias": pay104["fixture_key"],
            "operations": [
                (
                    "POST 1 synthetic client-feedback comment on PAY-1 "
                    "(marked [Synthetic Demo Client Feedback])"
                ),
                (
                    f"POST {len(fixtures)} synthetic attachments to PAY-1 "
                    "via /rest/api/3/issue/PAY-1/attachments"
                ),
            ],
            "attachments": fixtures,
            "required_read_scopes": ["read:jira-work"],
            "required_temporary_seed_scopes": ["read:jira-work", "write:jira-work"],
            "estimated_cost": "$0 (Atlassian Jira Cloud Free plan)",
        },
        "cleanup_and_recovery": [
            "Close/revert test PR & delete pilot/pay-104-activity branch if needed",
            "Mark simulated deployments inactive via GitHub Deployments API",
            "Delete seeded comment & attachments on PAY-1 via Jira REST v3 if reset needed",
            "Retire and revoke GITHUB_SEED_TOKEN and JIRA_SEED_TOKEN immediately after Phase 2",
        ],
    }


def _gh_upsert_file(
    client: httpx.Client,
    *,
    repo: str,
    branch: str,
    path: str,
    content_text: str,
    message: str,
    headers: dict[str, str],
) -> str | None:
    """Idempotently create or update a file on a GitHub branch; returns commit SHA or None."""
    import base64 as _b64

    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    r_get = client.get(url, params={"ref": branch}, headers=headers)
    encoded = _b64.b64encode(content_text.encode("utf-8")).decode("ascii")
    payload: dict[str, Any] = {"message": message, "content": encoded, "branch": branch}
    if r_get.status_code == 200:
        existing = r_get.json()
        existing_bytes = _b64.b64decode(existing.get("content", ""))
        if existing_bytes.decode("utf-8", errors="ignore") == content_text:
            return None
        payload["sha"] = existing["sha"]
    r_put = client.put(url, json=payload, headers=headers)
    if r_put.status_code not in {200, 201}:
        raise RuntimeError(f"GitHub upsert failed for {path}: {r_put.status_code} {r_put.text}")
    return str(r_put.json()["commit"]["sha"])


def apply_live_synthetic_seeding() -> dict[str, Any]:
    """Execute approved idempotent synthetic GitHub + Jira seeding using temporary seed tokens."""
    import time as _time

    load_dotenv(ROOT / ".env")
    gh_seed = os.environ.get("GITHUB_SEED_TOKEN", "").strip()
    jr_seed = os.environ.get("JIRA_SEED_TOKEN", "").strip()
    jr_email = os.environ.get("JIRA_USER_EMAIL", "").strip()
    jr_cloud = os.environ.get("JIRA_CLOUD_ID", "").strip()
    if not gh_seed or not jr_seed:
        raise RuntimeError("GITHUB_SEED_TOKEN and JIRA_SEED_TOKEN are required for --apply")

    repo = "Nithesraa/sarathi-payment-demo"
    branch = "pilot/pay-104-activity"
    gh_hdr = {
        "Authorization": f"Bearer {gh_seed}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    summary: dict[str, Any] = {"github": {}, "jira": {}}

    with httpx.Client(timeout=30.0) as client:
        # 1. Ensure branch exists from main
        r_main = client.get(
            f"https://api.github.com/repos/{repo}/git/ref/heads/main", headers=gh_hdr
        )
        r_main.raise_for_status()
        main_sha = r_main.json()["object"]["sha"]
        r_br = client.get(
            f"https://api.github.com/repos/{repo}/git/ref/heads/{branch}", headers=gh_hdr
        )
        if r_br.status_code == 404:
            r_mk = client.post(
                f"https://api.github.com/repos/{repo}/git/refs",
                json={"ref": f"refs/heads/{branch}", "sha": main_sha},
                headers=gh_hdr,
            )
            r_mk.raise_for_status()
            summary["github"]["branch_created"] = True
        else:
            summary["github"]["branch_created"] = False

        # 2. Synthetic code commit + synthetic CI workflow (runs on ubuntu-latest, <10s, free tier)
        c1 = _gh_upsert_file(
            client,
            repo=repo,
            branch=branch,
            path="src/gateway_retry.py",
            content_text=(
                '"""Synthetic Payment Gateway v2 retry stub for PAY-104 (PAY-1)."""\n\n'
                "def retry_delay_seconds(attempt: int) -> int:\n"
                "    return min(8, 2 ** attempt)\n"
            ),
            message="PAY-104 (PAY-1): Implement synthetic payment gateway v2 retry stub",
            headers=gh_hdr,
        )
        wf_yml = (
            "name: Sarathi Synthetic CI\n"
            "on:\n"
            "  push:\n"
            f"    branches: [{branch}, main]\n"
            "jobs:\n"
            "  unit-tests:\n"
            "    runs-on: ubuntu-latest\n"
            "    timeout-minutes: 1\n"
            "    steps:\n"
            "      - run: echo 'Synthetic unit tests passed for PAY-104'\n"
            "  sandbox-smoke:\n"
            "    runs-on: ubuntu-latest\n"
            "    timeout-minutes: 1\n"
            "    steps:\n"
            "      - run: echo 'Sandbox credentials missing for PAY-106' && exit 1\n"
        )
        try:
            c2 = _gh_upsert_file(
                client,
                repo=repo,
                branch=branch,
                path=".github/workflows/sarathi-synthetic-ci.yml",
                content_text=wf_yml,
                message="PAY-104 (PAY-1): Add synthetic CI workflow (pass + fail jobs)",
                headers=gh_hdr,
            )
            summary["github"]["workflow_file_skipped_403"] = False
        except RuntimeError as exc:
            if "403" in str(exc):
                c2 = None
                summary["github"]["workflow_file_skipped_403"] = True
            else:
                raise

        # Resolve latest branch SHA
        r_head = client.get(
            f"https://api.github.com/repos/{repo}/git/ref/heads/{branch}", headers=gh_hdr
        )
        r_head.raise_for_status()
        head_sha = r_head.json()["object"]["sha"]
        summary["github"]["commits_created"] = [c for c in (c1, c2) if c]
        summary["github"]["head_sha"] = head_sha

        # 3. Open PR targeting main if none exists
        r_prs = client.get(
            f"https://api.github.com/repos/{repo}/pulls",
            params={"state": "all", "head": f"Nithesraa:{branch}", "base": "main"},
            headers=gh_hdr,
        )
        r_prs.raise_for_status()
        prs = r_prs.json()
        if not prs:
            r_pr = client.post(
                f"https://api.github.com/repos/{repo}/pulls",
                json={
                    "title": "PAY-104 (PAY-1): Synthetic payment gateway v2 retry & CI",
                    "head": branch,
                    "base": "main",
                    "body": "Synthetic pilot PR linked to PAY-104 / PAY-1.",
                },
                headers=gh_hdr,
            )
            r_pr.raise_for_status()
            pr_obj = r_pr.json()
            summary["github"]["pr_created"] = pr_obj["number"]
        else:
            pr_obj = prs[0]
            summary["github"]["pr_created"] = None
        summary["github"]["pr_number"] = pr_obj["number"]

        # 4. Commit statuses on head_sha
        status_results: dict[str, Any] = {}
        for ctx, state, desc in (
            ("ci/sarathi-unit-tests", "success", "Synthetic unit tests passed"),
            ("ci/sarathi-sandbox-gate", "failure", "Missing partner sandbox credentials"),
        ):
            r_st = client.post(
                f"https://api.github.com/repos/{repo}/statuses/{head_sha}",
                json={"state": state, "context": ctx, "description": desc},
                headers=gh_hdr,
            )
            status_results[ctx] = r_st.status_code
        summary["github"]["commit_statuses_http"] = status_results

        # 5. Simulated staging (success) & production (failure) deployments (idempotent)
        r_deps = client.get(
            f"https://api.github.com/repos/{repo}/deployments",
            params={"sha": head_sha},
            headers=gh_hdr,
        )
        r_deps.raise_for_status()
        existing_envs = {d["environment"]: d["id"] for d in r_deps.json()}
        dep_summary: dict[str, Any] = {}
        for env, st_state, desc in (
            ("staging", "success", "Simulated staging smoke check passed"),
            (
                "production",
                "failure",
                "Simulated rollback: missing partner sandbox credential sign-off",
            ),
        ):
            if env not in existing_envs:
                r_d = client.post(
                    f"https://api.github.com/repos/{repo}/deployments",
                    json={
                        "ref": head_sha,
                        "environment": env,
                        "auto_merge": False,
                        "required_contexts": [],
                        "description": f"Synthetic {env} deployment for PAY-104 (PAY-1)",
                    },
                    headers=gh_hdr,
                )
                r_d.raise_for_status()
                did = r_d.json()["id"]
                client.post(
                    f"https://api.github.com/repos/{repo}/deployments/{did}/statuses",
                    json={"state": st_state, "description": desc},
                    headers=gh_hdr,
                ).raise_for_status()
                dep_summary[env] = {"created": True, "id": did, "state": st_state}
            else:
                dep_summary[env] = {"created": False, "id": existing_envs[env], "state": st_state}
        summary["github"]["deployments"] = dep_summary

        # Brief wait for GitHub Actions run to register/complete
        _time.sleep(15)
        r_runs = client.get(
            f"https://api.github.com/repos/{repo}/actions/runs",
            params={"per_page": 5},
            headers=gh_hdr,
        )
        if r_runs.status_code == 200:
            runs = r_runs.json().get("workflow_runs", [])
            summary["github"]["workflow_runs_count"] = len(runs)
            if runs:
                summary["github"]["latest_run_status"] = (
                    f"{runs[0].get('status')}:{runs[0].get('conclusion')}"
                )

        # 6. Jira PAY-1 comment + 7 synthetic attachments (idempotent)
        j_hdr = {
            "Authorization": "Basic "
            + base64.b64encode(f"{jr_email}:{jr_seed}".encode()).decode(),
            "Accept": "application/json",
        }
        j_base = f"https://api.atlassian.com/ex/jira/{jr_cloud}"
        r_cmts = client.get(f"{j_base}/rest/api/3/issue/PAY-1/comment", headers=j_hdr)
        r_cmts.raise_for_status()
        existing_texts = json.dumps(r_cmts.json().get("comments", []))
        if "[Synthetic Demo Client Feedback]" not in existing_texts:
            r_post_c = client.post(
                f"{j_base}/rest/api/3/issue/PAY-1/comment",
                json={
                    "body": {
                        "type": "doc",
                        "version": 1,
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": (
                                            "[Synthetic Demo Client Feedback] Priya Nair (Client): "
                                            "Staging checkout returns 504 timeout and sandbox "
                                            "credentials are still missing. See attached PNG, "
                                            "JPEG, PDF, DOCX, TXT, MD, and CSV test artifacts."
                                        ),
                                    }
                                ],
                            }
                        ],
                    }
                },
                headers=j_hdr,
            )
            r_post_c.raise_for_status()
            summary["jira"]["comment_created"] = r_post_c.json().get("id")
        else:
            summary["jira"]["comment_created"] = "already_exists"

        r_iss = client.get(
            f"{j_base}/rest/api/3/issue/PAY-1",
            params={"fields": "attachment"},
            headers=j_hdr,
        )
        r_iss.raise_for_status()
        existing_files = {
            a["filename"] for a in (r_iss.json().get("fields", {}).get("attachment") or [])
        }
        uploaded: list[str] = []
        skipped: list[str] = []
        for path in sorted(ATT_DIR.iterdir()):
            if not path.is_file():
                continue
            if path.name in existing_files:
                skipped.append(path.name)
                continue
            with open(path, "rb") as fh:
                r_up = client.post(
                    f"{j_base}/rest/api/3/issue/PAY-1/attachments",
                    headers={
                        "Authorization": j_hdr["Authorization"],
                        "X-Atlassian-Token": "no-check",
                    },
                    files={"file": (path.name, fh)},
                )
            r_up.raise_for_status()
            uploaded.append(path.name)
        summary["jira"]["attachments_uploaded"] = uploaded
        summary["jira"]["attachments_skipped"] = skipped

    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    preflight = run_preflight()
    if args.apply:
        applied = apply_live_synthetic_seeding()
        print(json.dumps({"preflight": preflight, "applied": applied}, indent=2))
    else:
        plan = build_dry_run_plan()
        print(json.dumps({"preflight": preflight, "dry_run_plan": plan}, indent=2))


if __name__ == "__main__":
    main()
