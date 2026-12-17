"""
DeployMind agent: the three memory moments.

  1. diagnose()       - RECALL when a build fails: "seen this before, root cause was X, here's what fixed it"
  2. risk_briefing()  - RECALL before a deploy: risk score computed from remembered outcomes of similar changes
  3. record_feedback()/resolve() - RETAIN outcomes so the next answer is better (Interaction 1 vs 20)

Every new pipeline event is RETAINED as it arrives (see ingest_event()).
"""
from __future__ import annotations

import json
import logging
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import llm
from .events import store
from .memory import (MemoryItem, dedupe_by_event, event_to_memory, feedback_to_memory, get_memory)
from .signatures import fingerprint, generic_advice, missing_var

log = logging.getLogger("deploymind.agent")
IST = timezone(timedelta(hours=5, minutes=30))


def now_iso() -> str:
    return datetime.now(IST).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- ingest (RETAIN)
async def ingest_event(ev: dict, retain: bool = True) -> dict:
    ev.setdefault("id", f"live-{uuid.uuid4().hex[:8]}")
    ev.setdefault("timestamp", now_iso())
    ev.setdefault("weekday", datetime.fromisoformat(ev["timestamp"]).strftime("%A"))
    ev.setdefault("run_id", int(datetime.now().timestamp()) % 100000)
    ev.setdefault("commit_sha", uuid.uuid4().hex[:7])
    ev.setdefault("branch", "main")
    ev.setdefault("source", "live")
    for k in ("root_cause", "fix", "fixed_by", "time_to_fix_min"):
        ev.setdefault(k, None)
    if ev.get("status", "failure") != "success" and not ev.get("error_signature"):
        ev["error_signature"] = fingerprint(ev.get("error_log", ""))
    ev.setdefault("status", "failure")
    store.add_live(ev)
    if retain:
        await get_memory().retain([event_to_memory(ev)])
    return ev


# ---------------------------------------------------------------- evidence helpers
def _enrich(items: list[MemoryItem], exclude: str | None = None) -> list[dict]:
    out = []
    for it in dedupe_by_event(items):
        if exclude and it.event_id == exclude:
            continue
        ev = store.get(it.event_id) if it.event_id else None
        kind = it.metadata.get("kind") or ("feedback" if "kind:feedback" in it.tags else "pipeline_event")
        row = dict(memory=it.text[:900], score=it.score, kind=kind, event_id=it.event_id,
                   verdict=it.metadata.get("verdict"))
        if ev and kind != "feedback":
            row.update(date=ev["timestamp"][:16].replace("T", " "), weekday=ev["weekday"], service=ev["service"],
                       env=ev["env"], status=ev["status"], signature=ev.get("error_signature"),
                       change_type=ev["change_type"], author=ev["author"], root_cause=ev.get("root_cause"),
                       fix=ev.get("fix"), fixed_by=ev.get("fixed_by"), time_to_fix_min=ev.get("time_to_fix_min"),
                       source=ev.get("source"))
        else:
            row.update(date=(it.when or it.metadata.get("timestamp") or "")[:16].replace("T", " "),
                       service=it.metadata.get("service"), signature=it.metadata.get("error_signature"),
                       status=it.metadata.get("status"))
        out.append(row)
    return out


def _status_of(row: dict) -> str | None:
    if row.get("status"):
        return row["status"]
    t = row["memory"].upper()
    if "ROLLED BACK" in t:
        return "rolled_back"
    if "FAILED" in t:
        return "failure"
    if "SUCCEEDED" in t:
        return "success"
    return None


# ---------------------------------------------------------------- 1. diagnose (RECALL on failure)
async def diagnose(event_id: str, memory_on: bool = True) -> dict:
    ev = store.get(event_id)
    if not ev:
        raise KeyError(event_id)
    sig = ev.get("error_signature") or fingerprint(ev.get("error_log", ""))
    log_tail = "\n".join((ev.get("error_log") or "").splitlines()[-10:])
    evidence: list[dict] = []
    if memory_on:
        mem = get_memory()
        q = f"{ev['service']} {ev['env']} {ev['stage']} failure {sig}. {log_tail}"
        hits = await mem.recall(q, limit=10)
        fb = await mem.recall(f"feedback on suggested fix for {sig} {ev['service']}", tags=["kind:feedback"],
                              tags_match="any_strict", limit=6)
        evidence = _enrich(hits + fb, exclude=ev["id"])
        cutoff = ev["timestamp"][:16].replace("T", " ")
        evidence = [r for r in evidence if not r.get("date") or r["date"] <= cutoff]  # no memories from the future
        # keep the relevant ones: same signature first, then highest scores
        evidence.sort(key=lambda r: (r.get("signature") != sig, -r["score"]))
        evidence = [r for r in evidence if r.get("signature") == sig or r["score"] >= 0.45][:8]

    result = None
    if llm.available():
        try:
            result = await _diagnose_llm(ev, sig, log_tail, evidence, memory_on)
        except Exception as e:  # noqa: BLE001
            log.warning("LLM diagnose failed, using rule-based fallback: %s", e)
    if result is None:
        result = _diagnose_rules(ev, sig, evidence, memory_on)

    result.update(event_id=ev["id"], signature=sig, memory_on=memory_on, evidence=evidence,
                  generated_at=now_iso(), engine="llm" if llm.available() and result.get("_llm") else "rules")
    result.pop("_llm", None)
    if ev.get("source") == "live":
        prior = [e for e in store.live if e.get("diagnosis") and e["id"] != ev["id"]]
        result["interaction"] = (ev.get("diagnosis") or {}).get("interaction") or len(prior) + 1
        key = "diagnosis" if memory_on else "diagnosis_memory_off"
        store.update(ev["id"], **{key: result})
    return result


DIAG_SYSTEM = """You are DeployMind, a senior release engineer agent watching a GitHub Actions CI/CD pipeline.
You get a failing run and (maybe) MEMORIES of past pipeline incidents recalled from long-term memory, including
engineer feedback (CONFIRMED fixes are verified; REJECTED suggestions must not be repeated as the primary fix).
Rules:
- Only claim "seen before" if a memory is clearly the same failure pattern (same signature or same mechanism).
- When seen before, be specific: cite dates/services from memory, and give the fix that actually worked, verbatim commands/paths.
- When there are no relevant memories, give honest generic troubleshooting and say this is a new pattern.
- Confidence: 0-100. Generic advice should be <= 40. A pattern confirmed by engineers can be 85+.
Reply ONLY with JSON:
{"headline": str, "seen_before": bool, "times_seen": int, "root_cause": str, "fix_steps": [str],
 "prevention": str, "confidence": int, "cited_event_ids": [str]}"""


async def _diagnose_llm(ev, sig, log_tail, evidence, memory_on) -> dict:
    mem_block = "MEMORY IS OFF for this run (no recall)." if not memory_on else (
        "RECALLED MEMORIES:\n" + json.dumps([{k: v for k, v in r.items() if k not in ("score",)} for r in evidence], indent=1)
        if evidence else "RECALLED MEMORIES: none relevant.")
    user = (f"FAILING RUN\nservice={ev['service']} env={ev['env']} stage={ev['stage']} change_type={ev['change_type']}\n"
            f"commit {ev['commit_sha']} by {ev['author']}: {ev['commit_message']}\nfiles: {', '.join(ev['files_changed'])}\n"
            f"fingerprint: {sig}\nlog tail:\n{log_tail}\n\n{mem_block}")
    out = await llm.chat_json([{"role": "system", "content": DIAG_SYSTEM}, {"role": "user", "content": user}])
    out["fix_steps"] = [str(s) for s in out.get("fix_steps", [])][:6]
    out["confidence"] = int(max(0, min(100, int(out.get("confidence", 30)))))
    out["_llm"] = True
    return out


def _diagnose_rules(ev, sig, evidence, memory_on) -> dict:
    same = [r for r in evidence if r.get("signature") == sig and r["kind"] != "feedback" and r.get("fix")]
    confirmed = [r for r in evidence if r["kind"] == "feedback" and r.get("verdict") == "confirmed"]
    rejected = [r for r in evidence if r["kind"] == "feedback" and r.get("verdict") == "rejected"]
    var = missing_var(ev.get("error_log", ""))
    if memory_on and same:
        same.sort(key=lambda r: r.get("date", ""), reverse=True)
        best = same[0]
        conf = min(95, 55 + 10 * len(same) + 15 * len(confirmed) - 10 * len(rejected))
        steps = [best["fix"]]
        if var and var not in best["fix"]:
            steps.insert(0, f"The missing variable this time is {var}: apply the same fix for it in the {ev['env']} environment.")
        elif best.get("env") and best["env"] != ev["env"]:
            steps.insert(0, f"Same mistake as the {best['env']} incident on {best['date']}, now in {ev['env']}: "
                            f"apply that fix to the {ev['env']} config (e.g. deploy/k8s/{'prod' if ev['env'] == 'production' else ev['env']}/).")
        if len(same) > 1 and same[1].get("fix") and same[1]["fix"] != best["fix"]:
            steps.append(f"Earlier variant ({same[1]['date']}): {same[1]['fix']}")
        return dict(
            headline=f"Seen this before: {len(same)} similar {sig} incident(s), most recently {best['date']} in {best['service']}.",
            seen_before=True, times_seen=len(same), root_cause=best.get("root_cause") or "",
            fix_steps=steps, prevention="Add the check that prevented recurrence last time to CI for this service.",
            confidence=conf, cited_event_ids=[r["event_id"] for r in same[:4]])
    msg = f"Missing setting {var} in {ev['env']}." if var else "New failure pattern - no matching incident in memory."
    return dict(headline=msg if memory_on else f"Generic analysis (memory off): {msg}",
                seen_before=False, times_seen=0,
                root_cause="Unknown - not enough history." if not var else f"{var} is required by the app but not set in {ev['env']}.",
                fix_steps=generic_advice(sig), prevention="", confidence=30 if var else 20, cited_event_ids=[])


# ---------------------------------------------------------------- 2. pre-deploy risk (RECALL before deploy)
async def risk_briefing(service: str, change_type: str, env: str = "production", weekday: str | None = None,
                        files: list[str] | None = None, memory_on: bool = True) -> dict:
    weekday = weekday or datetime.now(IST).strftime("%A")
    files = files or []
    if not memory_on:
        return dict(service=service, change_type=change_type, env=env, weekday=weekday, memory_on=False,
                    risk_score=None, level="unknown", headline="No memory: cannot assess history-based risk.",
                    stats={}, causes=[], briefing=["Run the standard checklist: tests green, rollback plan ready, on-call aware."],
                    evidence=[])
    mem = get_memory()
    q = f"{service} {change_type} change deployed to {env} on a {weekday}; files {', '.join(files)}; outcome and fix"
    hits = await mem.recall(q, tags=[f"service:{service}", f"change:{change_type}"], tags_match="all_strict", limit=40)
    rows = [r for r in _enrich(hits) if r["kind"] != "feedback"]
    for r in rows:
        r["status"] = _status_of(r)
    rows = [r for r in rows if r["status"]]
    exact = [r for r in rows if r.get("weekday") == weekday and r.get("env") == env]
    basis, basis_label = (exact, f"{service} {change_type} changes to {env} on {weekday}s") if len(exact) >= 3 else \
        (rows, f"{service} {change_type} changes")
    basis.sort(key=lambda r: r.get("date", ""), reverse=True)
    last = basis[:6]
    k = sum(r["status"] != "success" for r in last)
    n = len(last)
    all_fail = sum(r["status"] != "success" for r in basis)
    score = round(100 * (k + 0.5) / (n + 1)) if n else 25
    if weekday == "Friday" and env == "production":
        score = min(99, score + 5)
    level = "high" if score >= 60 else "medium" if score >= 30 else "low"
    causes = Counter(r.get("signature") for r in basis if r["status"] != "success" and r.get("signature"))
    cause_rows = []
    for sig, c in causes.most_common(4):
        ex = next(r for r in basis if r.get("signature") == sig)
        cause_rows.append(dict(signature=sig, count=c, root_cause=ex.get("root_cause"), fix=ex.get("fix"), last_seen=ex.get("date")))
    headline = (f"This change pattern failed {k} of the last {n} times ({basis_label})." if n
                else "No similar changes in memory yet - treat as unknown risk.")
    result = dict(service=service, change_type=change_type, env=env, weekday=weekday, memory_on=True,
                  risk_score=score, level=level, headline=headline,
                  stats=dict(last_n=n, failed_last_n=k, total_similar=len(basis), total_failed=all_fail, basis=basis_label),
                  causes=cause_rows, evidence=last)
    result["briefing"] = await _risk_narrative(result)
    return result


async def _risk_narrative(r: dict) -> list[str]:
    base = [f"{c['count']}x {c['signature']}: {c['fix']}" for c in r["causes"] if c.get("fix")]
    if not llm.available() or not r["stats"].get("last_n"):
        pre = [f"Before deploying, rule out the known causes ({len(r['causes'])}) - here is what fixed each one:"] if base else []
        return pre + base
    try:
        out = await llm.chat_json([
            {"role": "system", "content": "You are DeployMind. Write a pre-deploy risk briefing as JSON {\"bullets\": [str]} "
                                          "with 3-5 short, specific, actionable bullets grounded ONLY in the provided history. "
                                          "Each known failure cause becomes a concrete pre-flight check with the fix that worked."},
            {"role": "user", "content": json.dumps({k: r[k] for k in ("service", "change_type", "env", "weekday", "headline", "stats", "causes")})},
        ], max_tokens=700)
        return [str(b) for b in out.get("bullets", [])][:5] or base
    except Exception as e:  # noqa: BLE001
        log.warning("risk narrative fallback: %s", e)
        return base


# ---------------------------------------------------------------- 3. learn (RETAIN outcomes)
async def resolve(event_id: str, root_cause: str, fix: str, fixed_by: str = "on-call") -> dict:
    ev = store.get(event_id)
    if not ev:
        raise KeyError(event_id)
    t0 = datetime.fromisoformat(ev["timestamp"])
    ttf = max(1, int((datetime.now(IST) - t0).total_seconds() // 60))
    ev = store.update(event_id, root_cause=root_cause, fix=fix, fixed_by=fixed_by, time_to_fix_min=ttf) or ev
    await get_memory().retain([event_to_memory(ev)])  # same document_id -> memory updated with the fix
    return ev


async def record_feedback(event_id: str, verdict: str, note: str = "", engineer: str = "on-call") -> dict:
    ev = store.get(event_id)
    if not ev:
        raise KeyError(event_id)
    diag = ev.get("diagnosis") or {}
    fb = dict(id=f"fb-{uuid.uuid4().hex[:8]}", event_id=event_id, verdict=verdict, note=note, engineer=engineer,
              service=ev["service"], error_signature=ev.get("error_signature"), timestamp=now_iso(),
              suggestion=" | ".join(diag.get("fix_steps", []))[:600] or "n/a", source=ev.get("source", "live"))
    store.add_feedback(event_id, fb)
    await get_memory().retain([feedback_to_memory(fb)])
    return fb


def insights() -> dict:
    rows = []
    for e in store.live:
        d = e.get("diagnosis")
        if not d:
            continue
        verdicts = [f["verdict"] for f in e.get("feedback", [])]
        rows.append(dict(interaction=d.get("interaction"), event_id=e["id"], service=e["service"], signature=e.get("error_signature"),
                         seen_before=d.get("seen_before"), confidence=d.get("confidence"), evidence=len(d.get("evidence", [])),
                         verdict=verdicts[-1] if verdicts else None, resolved=bool(e.get("fix"))))
    rows.sort(key=lambda r: r["interaction"] or 0)
    fb = store.feedback
    return dict(interactions=rows, feedback_total=len(fb), confirmed=sum(f["verdict"] == "confirmed" for f in fb),
                rejected=sum(f["verdict"] == "rejected" for f in fb))


# ---------------------------------------------------------------- chat (tool-calling agent)
TOOLS = [
    {"type": "function", "function": {"name": "search_memory", "description": "Semantic search over remembered pipeline events, incidents, fixes and engineer feedback.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "service": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "risk_check", "description": "History-based pre-deploy risk score for a planned change.",
     "parameters": {"type": "object", "properties": {"service": {"type": "string"},
                                                     "change_type": {"type": "string", "enum": ["code", "config", "deps", "infra", "migration"]},
                                                     "env": {"type": "string", "enum": ["staging", "production"]},
                                                     "weekday": {"type": "string"}}, "required": ["service", "change_type"]}}},
    {"type": "function", "function": {"name": "recent_failures", "description": "List the most recent failed or rolled-back runs.",
     "parameters": {"type": "object", "properties": {"service": {"type": "string"}, "limit": {"type": "integer"}}}}},
]
CHAT_SYSTEM = ("You are DeployMind, a CI/CD reliability agent with long-term memory of every build, deploy, failure, fix and "
               "rollback. Always use tools to ground answers in memory; cite dates and services; be concise and practical. "
               "Today is {today}.")


async def _run_tool(name: str, args: dict) -> dict:
    if name == "search_memory":
        tags = [f"service:{args['service']}"] if args.get("service") else None
        rows = _enrich(await get_memory().recall(args["query"], tags=tags, tags_match="any_strict" if tags else "any", limit=8))
        return {"memories": [{k: r.get(k) for k in ("date", "service", "env", "status", "signature", "root_cause", "fix", "kind", "verdict", "memory")} for r in rows[:8]]}
    if name == "risk_check":
        r = await risk_briefing(args["service"], args.get("change_type", "config"), args.get("env", "production"), args.get("weekday"))
        return {k: r[k] for k in ("headline", "risk_score", "level", "stats", "causes", "briefing")}
    if name == "recent_failures":
        evs = store.query(args.get("service"), only_failures=True, limit=int(args.get("limit") or 8))
        return {"runs": [{k: e.get(k) for k in ("timestamp", "service", "env", "status", "error_signature", "fix")} for e in evs]}
    return {"error": f"unknown tool {name}"}


SERVICES = ["payments-service", "checkout-service", "orders-service", "inventory-service", "auth-service",
            "search-service", "notification-service", "ledger-service", "api-gateway"]


async def chat(message: str, history: list[dict] | None = None) -> dict:
    used: list[dict] = []
    if llm.available():
        msgs = [{"role": "system", "content": CHAT_SYSTEM.format(today=datetime.now(IST).strftime("%A %d %b %Y"))}]
        msgs += (history or [])[-8:] + [{"role": "user", "content": message}]
        try:
            for _ in range(4):
                m = await llm.chat(msgs, tools=TOOLS)
                calls = m.get("tool_calls") or []
                if not calls:
                    return dict(answer=m.get("content") or "", tools=used, engine="llm")
                msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
                for c in calls:
                    try:
                        args = json.loads(c["function"].get("arguments") or "{}")
                        res = await _run_tool(c["function"]["name"], args)
                    except Exception as e:  # bad arguments from the model -> tell it, let it retry
                        args, res = {}, {"error": f"tool failed: {e}"}
                    used.append({"tool": c["function"]["name"], "args": args})
                    msgs.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(res)[:6000]})
            m = await llm.chat(msgs)  # force a final answer
            return dict(answer=m.get("content") or "", tools=used, engine="llm")
        except Exception as e:  # noqa: BLE001
            log.warning("chat LLM failed, falling back: %s", e)
    # rule-based fallback: route by intent
    low = message.lower()
    svc = next((s for s in SERVICES if s.split("-")[0] in low), None)
    if svc and any(w in low for w in ("risk", "deploy", "ship", "safe", "friday")):
        ct = next((c for c in ("config", "deps", "migration", "infra", "code") if c in low), "config")
        wd = next((d for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday") if d.lower() in low), None)
        r = await risk_briefing(svc, ct, "production", wd)
        used.append({"tool": "risk_check", "args": {"service": svc, "change_type": ct, "weekday": wd}})
        ans = f"**Risk {r['risk_score']}/100 ({r['level']})** - {r['headline']}\n" + "\n".join(f"- {b}" for b in r["briefing"])
        return dict(answer=ans, tools=used, engine="rules")
    res = await _run_tool("search_memory", {"query": message, "service": svc})
    used.append({"tool": "search_memory", "args": {"query": message, "service": svc}})
    mems = res["memories"]
    if not mems:
        return dict(answer="I don't have anything in memory about that yet.", tools=used, engine="rules")
    groups: dict[str, list[dict]] = {}
    for m in mems:
        groups.setdefault(m.get("fix") or m.get("memory", "")[:200], []).append(m)
    lines = []
    for fix, ms in list(groups.items())[:4]:
        dates = sorted(x.get("date") or "" for x in ms)
        when = f"{len(ms)}x, {dates[0][:10]} → {dates[-1][:10]}" if len(ms) > 1 else dates[0][:16]
        head = f"{ms[0].get('service') or ''} {ms[0].get('signature') or ''}".strip()
        lines.append(f"- **{head}** ({when}): {fix}")
    return dict(answer="Here is what I remember:\n" + "\n".join(lines), tools=used, engine="rules")
