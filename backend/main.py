"""DeployMind API (FastAPI). Run:  uvicorn backend.main:app --reload --port 8000"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, config, github, llm
from .events import store
from .memory import get_memory
from .scenarios import SCENARIOS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
from contextlib import asynccontextmanager  # noqa: E402


@asynccontextmanager
async def lifespan(_app):
    await _autoseed()
    yield


app = FastAPI(title="DeployMind", version="1.0", description="CI/CD agent with long-term memory (Hindsight)",
              lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/vendor", StaticFiles(directory=config.FRONTEND_DIR / "vendor"), name="vendor")


# ------------------------------------------------------------------ models
class ResolveIn(BaseModel):
    root_cause: str = Field(min_length=3)
    fix: str = Field(min_length=3)
    fixed_by: str = "on-call"


class FeedbackIn(BaseModel):
    verdict: Literal["confirmed", "rejected"]
    note: str = ""
    engineer: str = "on-call"


class RiskIn(BaseModel):
    service: str
    change_type: Literal["code", "config", "deps", "infra", "migration"] = "config"
    env: Literal["staging", "production"] = "production"
    weekday: str | None = None
    files: list[str] = []
    memory_on: bool = True


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict] = []


class IngestIn(BaseModel):
    service: str
    env: str = "staging"
    status: Literal["success", "failure", "rolled_back"] = "failure"
    workflow: str = "ci"
    stage: str = "build"
    commit_sha: str | None = None
    commit_message: str = ""
    author: str = "unknown"
    files_changed: list[str] = []
    change_type: str | None = None
    error_log: str = ""
    repo: str | None = None
    run_id: int | None = None


def _ev_or_404(event_id: str) -> dict:
    ev = store.get(event_id)
    if not ev:
        raise HTTPException(404, f"event {event_id} not found")
    return ev


async def _autoseed():
    """Zero-setup mode: if running on local memory and it is empty, load the synthetic history."""
    from .memory import LocalMemory, event_to_memory
    mem = get_memory()
    if isinstance(mem, LocalMemory) and not mem.items:
        await mem.retain([event_to_memory(e) for e in store.history])
        logging.getLogger("deploymind").info("local memory seeded with %d events", len(store.history))


# ------------------------------------------------------------------ meta
@app.get("/")
async def index():
    return FileResponse(config.FRONTEND_DIR / "index.html")


@app.get("/api/status")
async def status():
    mem = get_memory()
    evs = store.all()
    return dict(memory_backend=mem.name, bank=config.HINDSIGHT_BANK if mem.name == "hindsight" else None,
                llm=config.GROQ_MODEL if llm.available() else "rules (no GROQ_API_KEY)",
                events=len(evs), failures=sum(e["status"] != "success" for e in evs),
                live_events=len(store.live), memory_stats=await mem.stats())


@app.get("/api/services")
async def services():
    return sorted({e["service"] for e in store.all()})


@app.get("/api/timeline")
async def timeline(service: str | None = None, failures: bool = False, limit: int = 150):
    return store.query(service, failures, min(limit, 1000))


@app.get("/api/events/{event_id}")
async def get_event(event_id: str):
    return _ev_or_404(event_id)


@app.get("/api/scenarios")
async def scenarios():
    return [{"id": k, "title": v["title"], "service": v["service"], "env": v["env"], "resolution": v["resolution"]}
            for k, v in SCENARIOS.items()]


# ------------------------------------------------------------------ the memory moments
@app.post("/api/simulate/{scenario_id}")
async def simulate(scenario_id: str, memory_on: bool = True):
    sc = SCENARIOS.get(scenario_id)
    if not sc:
        raise HTTPException(404, "unknown scenario")
    fields = {k: v for k, v in sc.items() if k not in ("title", "resolution")}
    ev = await agent.ingest_event(dict(fields, status="failure", scenario=scenario_id))
    diag = await agent.diagnose(ev["id"], memory_on=memory_on)
    return {"event": store.get(ev["id"]), "diagnosis": diag}


@app.post("/api/events/{event_id}/diagnose")
async def diagnose(event_id: str, memory_on: bool = True):
    _ev_or_404(event_id)
    return await agent.diagnose(event_id, memory_on=memory_on)


@app.post("/api/events/{event_id}/compare")
async def compare(event_id: str):
    _ev_or_404(event_id)
    off, on = await asyncio.gather(agent.diagnose(event_id, memory_on=False), agent.diagnose(event_id, memory_on=True))
    return {"memory_off": off, "memory_on": on}


@app.post("/api/events/{event_id}/resolve")
async def resolve(event_id: str, body: ResolveIn):
    _ev_or_404(event_id)
    return await agent.resolve(event_id, body.root_cause, body.fix, body.fixed_by)


@app.post("/api/events/{event_id}/feedback")
async def feedback(event_id: str, body: FeedbackIn):
    _ev_or_404(event_id)
    return await agent.record_feedback(event_id, body.verdict, body.note, body.engineer)


@app.post("/api/risk")
async def risk(body: RiskIn):
    return await agent.risk_briefing(body.service, body.change_type, body.env, body.weekday, body.files, body.memory_on)


@app.post("/api/chat")
async def chat(body: ChatIn):
    return await agent.chat(body.message, body.history)


@app.get("/api/insights")
async def insights():
    return agent.insights()


@app.post("/api/demo/reset")
async def demo_reset():
    ids = store.reset_live()
    await get_memory().delete_documents(ids)
    return {"removed": len(ids)}


# ------------------------------------------------------------------ CI integration
def _markdown(diag: dict) -> str:
    lines = [f"### DeployMind: {diag.get('headline')}", f"**Confidence:** {diag.get('confidence')}%  ",
             f"**Root cause:** {diag.get('root_cause')}", "", "**Suggested fix:**"]
    lines += [f"{i + 1}. {s}" for i, s in enumerate(diag.get("fix_steps", []))]
    return "\n".join(lines)


@app.post("/api/ingest")
async def ingest(body: IngestIn):
    """Called from a GitHub Actions step (see .github/workflows/deploymind-example.yml)."""
    data = body.model_dump()
    data["change_type"] = data["change_type"] or github.guess_change_type(data["files_changed"])
    if not data["files_changed"] and data.get("repo") and data.get("commit_sha"):
        data["files_changed"] = await github.list_changed_files(data["repo"], data["commit_sha"])
    ev = await agent.ingest_event({k: v for k, v in data.items() if v is not None})
    if ev["status"] == "success":
        return {"event_id": ev["id"], "status": "remembered"}
    diag = await agent.diagnose(ev["id"])
    return {"event_id": ev["id"], "diagnosis": diag, "markdown": _markdown(diag)}


@app.post("/api/predeploy")
async def predeploy(body: RiskIn):
    r = await agent.risk_briefing(body.service, body.change_type, body.env, body.weekday, body.files)
    md = f"### DeployMind risk {r['risk_score']}/100 ({r['level']})\n{r['headline']}\n" + "\n".join(f"- {b}" for b in r["briefing"])
    return {**r, "markdown": md}


@app.post("/webhooks/github")
async def gh_webhook(request: Request):
    body = await request.body()
    if not github.verify_signature(body, request.headers.get("X-Hub-Signature-256")):
        raise HTTPException(401, "bad signature")
    if request.headers.get("X-GitHub-Event") != "workflow_run":
        return {"ignored": True}
    p = json.loads(body)
    run = p.get("workflow_run", {})
    if p.get("action") != "completed":
        return {"ignored": True}
    repo = p["repository"]["full_name"]
    conclusion = run.get("conclusion")
    files = await github.list_changed_files(repo, run["head_sha"])
    log_text, step = ("", None)
    if conclusion == "failure":
        log_text, step = await github.fetch_failed_log(repo, run["id"])
    ev = await agent.ingest_event(dict(
        service=p["repository"]["name"], env="production" if "deploy" in run.get("name", "").lower() else "staging",
        workflow=run.get("name", "ci"), stage=step or "build", status="success" if conclusion == "success" else "failure",
        commit_sha=run["head_sha"][:7], commit_message=(run.get("head_commit") or {}).get("message", "")[:200],
        author=(run.get("actor") or {}).get("login", "unknown"), files_changed=files,
        change_type=github.guess_change_type(files), error_log=log_text, run_id=run["id"]))
    if ev["status"] == "success":
        return {"event_id": ev["id"]}
    diag = await agent.diagnose(ev["id"])
    await github.comment_on_commit(repo, run["head_sha"], _markdown(diag))
    return {"event_id": ev["id"], "headline": diag.get("headline")}


@app.exception_handler(Exception)
async def on_error(_: Request, exc: Exception):
    logging.getLogger("deploymind").exception("unhandled: %s", exc)
    return JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}"})
