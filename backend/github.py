"""
GitHub Actions integration.

Two ways to feed DeployMind:
  A) Repository webhook (event: "Workflow runs") -> POST /webhooks/github
     DeployMind fetches the failed job's log via the REST API (needs GITHUB_TOKEN with actions:read).
  B) A final step in your workflow that POSTs to /api/ingest (see .github/workflows/deploymind-example.yml).
"""
from __future__ import annotations

import hashlib
import hmac
import io
import logging
import re
import zipfile

import httpx

from . import config

log = logging.getLogger("deploymind.github")
API = "https://api.github.com"


def verify_signature(body: bytes, header: str | None) -> bool:
    if not config.GITHUB_WEBHOOK_SECRET:
        return True
    if not header or not header.startswith("sha256="):
        return False
    mac = hmac.new(config.GITHUB_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, header.split("=", 1)[1])


def _h():
    return {"Authorization": f"Bearer {config.GITHUB_TOKEN}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


_TS = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ")


async def fetch_failed_log(repo: str, run_id: int, max_lines: int = 60) -> tuple[str, str | None]:
    """Return (log tail of first failed job, failed step name)."""
    if not config.GITHUB_TOKEN:
        return "", None
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        jobs = (await c.get(f"{API}/repos/{repo}/actions/runs/{run_id}/jobs", headers=_h())).json().get("jobs", [])
        failed = next((j for j in jobs if j.get("conclusion") == "failure"), None)
        if not failed:
            return "", None
        step = next((s["name"] for s in failed.get("steps", []) if s.get("conclusion") == "failure"), None)
        r = await c.get(f"{API}/repos/{repo}/actions/jobs/{failed['id']}/logs", headers=_h())
        text = r.text
        if r.headers.get("content-type", "").startswith("application/zip"):
            z = zipfile.ZipFile(io.BytesIO(r.content))
            text = "\n".join(z.read(n).decode(errors="ignore") for n in z.namelist())
    lines = [_TS.sub("", ln) for ln in text.splitlines()]
    # keep from the first error-ish line, capped
    idx = next((i for i, ln in enumerate(lines) if re.search(r"error|Traceback|FAILED|exit code", ln, re.I)), max(0, len(lines) - max_lines))
    return "\n".join(lines[idx: idx + max_lines]), step


async def list_changed_files(repo: str, sha: str) -> list[str]:
    if not config.GITHUB_TOKEN:
        return []
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{API}/repos/{repo}/commits/{sha}", headers=_h())
    return [f["filename"] for f in r.json().get("files", [])][:30] if r.status_code == 200 else []


def guess_change_type(files: list[str]) -> str:
    joined = " ".join(files).lower()
    if "migration" in joined or "alembic" in joined:
        return "migration"
    if re.search(r"requirements|package(-lock)?\.json|poetry\.lock|go\.sum|pom\.xml", joined):
        return "deps"
    if re.search(r"terraform|\.tf\b|helm/.*/templates", joined):
        return "infra"
    if re.search(r"\.ya?ml|\.conf|\.json|\.env|values", joined) and not re.search(r"\.(py|ts|js|java|go)\b", joined):
        return "config"
    return "code"


async def comment_on_commit(repo: str, sha: str, body: str) -> None:
    if not (config.GITHUB_TOKEN and config.GITHUB_COMMENT_ON_FAILURE):
        return
    async with httpx.AsyncClient(timeout=20) as c:
        await c.post(f"{API}/repos/{repo}/commits/{sha}/comments", headers=_h(), json={"body": body})


async def post_commit_status(repo: str, sha: str, state: str, description: str) -> None:
    """Optional: publish the pre-deploy risk as a commit status ('deploymind/risk')."""
    if not config.GITHUB_TOKEN:
        return
    async with httpx.AsyncClient(timeout=20) as c:
        await c.post(f"{API}/repos/{repo}/statuses/{sha}", headers=_h(),
                     json={"state": state, "description": description[:140], "context": "deploymind/risk"})
