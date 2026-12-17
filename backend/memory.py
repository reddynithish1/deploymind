"""
Memory layer for DeployMind.

Hindsight is the primary backend: every pipeline event, every fix and every piece of
engineer feedback is *retained*, and the agent *recalls* at two moments (build failure,
pre-deploy). A small local backend with the same interface exists so the app still runs
(and tests pass) without network access or API keys.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import config

log = logging.getLogger("deploymind.memory")


@dataclass
class MemoryItem:
    text: str
    document_id: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    score: float = 0.0
    when: str | None = None

    @property
    def event_id(self) -> str | None:
        return self.metadata.get("event_id") or self.document_id

    def to_dict(self) -> dict[str, Any]:
        return dict(text=self.text, document_id=self.document_id, metadata=self.metadata,
                    tags=self.tags, score=round(self.score, 3), when=self.when)


# ------------------------------------------------------------------ formatting
def event_to_memory(ev: dict) -> dict:
    """Turn a pipeline event into a natural-language memory + structured metadata/tags."""
    ts = datetime.fromisoformat(ev["timestamp"])
    when = ts.strftime("%a %d %b %Y %H:%M IST")
    status_word = {"success": "SUCCEEDED", "failure": "FAILED", "rolled_back": "FAILED and was ROLLED BACK"}[ev["status"]]
    lines = [
        f"[{when}] CI/CD run #{ev['run_id']} ({ev['workflow']}, {ev['env']}) for {ev['service']} {status_word}"
        + (f" at stage '{ev['stage']}'." if ev.get("stage") else "."),
        f"Commit {ev['commit_sha']} by {ev['author']}: \"{ev['commit_message']}\". Change type: {ev['change_type']}. "
        f"Day: {ev['weekday']}. Files changed: {', '.join(ev['files_changed'])}.",
    ]
    if ev["status"] != "success":
        tail = "\n".join((ev.get("error_log") or "").strip().splitlines()[-6:])
        lines.append(f"Error signature: {ev.get('error_signature')}.")
        lines.append(f"Error log excerpt:\n{tail}")
        if ev.get("root_cause"):
            lines.append(f"Root cause: {ev['root_cause']}")
        if ev.get("fix"):
            who = f" by {ev['fixed_by']}" if ev.get("fixed_by") else ""
            ttf = f" in {ev['time_to_fix_min']} min" if ev.get("time_to_fix_min") else ""
            lines.append(f"Fix that worked (resolved{who}{ttf}): {ev['fix']}")
        else:
            lines.append("Status: unresolved at the time of recording.")
    content = "\n".join(lines)
    meta = {
        "kind": "pipeline_event",
        "event_id": ev["id"],
        "service": ev["service"],
        "env": ev["env"],
        "status": ev["status"],
        "change_type": ev["change_type"],
        "weekday": ev["weekday"],
        "author": ev["author"],
        "timestamp": ev["timestamp"],
        "error_signature": ev.get("error_signature") or "",
        "source": ev.get("source", "history"),
    }
    tags = [f"service:{ev['service']}", f"env:{ev['env']}", f"status:{ev['status']}",
            f"change:{ev['change_type']}", f"day:{ev['weekday'][:3].lower()}", "kind:event"]
    if ev.get("error_signature"):
        tags.append(f"sig:{ev['error_signature']}")
    if ev.get("source") == "live":
        tags.append("live-demo")
    return dict(content=content, document_id=ev["id"], metadata=meta, tags=tags,
                timestamp=ev["timestamp"], context="CI/CD pipeline event (GitHub Actions)")


def feedback_to_memory(fb: dict) -> dict:
    verdict = fb["verdict"].upper()
    content = (
        f"[{fb['timestamp']}] Engineer {fb.get('engineer', 'on-call')} {verdict} DeployMind's suggestion for "
        f"{fb['service']} failure '{fb.get('error_signature') or 'unknown'}' (event {fb['event_id']}). "
        f"Suggested fix was: {fb['suggestion']}. "
        + (f"Engineer note: {fb['note']}. " if fb.get("note") else "")
        + ("This fix is VERIFIED to work for this failure pattern; prefer it next time."
           if fb["verdict"] == "confirmed" else
           "This suggestion did NOT work for this failure pattern; do not repeat it as the primary fix.")
    )
    meta = {"kind": "feedback", "verdict": fb["verdict"], "event_id": fb["event_id"],
            "service": fb["service"], "error_signature": fb.get("error_signature") or "",
            "timestamp": fb["timestamp"], "source": fb.get("source", "live")}
    tags = [f"service:{fb['service']}", "kind:feedback", f"verdict:{fb['verdict']}"]
    if fb.get("error_signature"):
        tags.append(f"sig:{fb['error_signature']}")
    if fb.get("source", "live") == "live":
        tags.append("live-demo")
    return dict(content=content, document_id=fb["id"], metadata=meta, tags=tags,
                timestamp=fb["timestamp"], context="Engineer feedback on an agent suggestion")


# ------------------------------------------------------------------ backends
class BaseMemory:
    name = "base"

    async def setup(self) -> None: ...
    async def retain(self, items: list[dict], background: bool = False) -> None: ...
    async def recall(self, query: str, tags: list[str] | None = None, tags_match: str = "any",
                     limit: int = 12) -> list[MemoryItem]: ...
    async def delete_documents(self, ids: list[str]) -> None: ...
    async def stats(self) -> dict: return {}


_TOKEN = re.compile(r"[a-z0-9_]+")
_STOP = set("the a an of to and in for on at by is was it this that with from be as or are were into".split())


def _tokens(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(text.lower()):
        if t in _STOP or len(t) < 2:
            continue
        out.append(t)
        if "_" in t:
            out.extend(p for p in t.split("_") if len(p) > 2)
    return out


class LocalMemory(BaseMemory):
    """Offline stand-in: BM25-ish keyword recall with tag filtering. Same interface as Hindsight."""
    name = "local"

    def __init__(self, path=config.LOCAL_MEMORY_FILE):
        self.path = path
        self.items: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        if path.exists():
            try:
                self.items = json.loads(path.read_text())
            except Exception:  # corrupted file -> start fresh
                self.items = {}

    def _save(self):
        self.path.write_text(json.dumps(self.items))

    async def retain(self, items, background=False):
        async with self._lock:
            for it in items:
                self.items[it["document_id"]] = it
            self._save()

    async def delete_documents(self, ids):
        async with self._lock:
            for i in ids:
                self.items.pop(i, None)
            self._save()

    @staticmethod
    def _tag_ok(item_tags, tags, mode):
        if not tags:
            return True
        s = set(item_tags)
        if mode.startswith("all"):
            return all(t in s for t in tags)
        return any(t in s for t in tags)

    async def recall(self, query, tags=None, tags_match="any", limit=12):
        q = Counter(_tokens(query))
        if not q:
            return []
        docs = [it for it in self.items.values() if self._tag_ok(it.get("tags", []), tags, tags_match)]
        if not docs:
            return []
        N = len(self.items) or 1
        df = Counter()
        toks = {}
        for it in self.items.values():
            tk = set(_tokens(it["content"]))
            toks[it["document_id"]] = tk
            df.update(tk)
        scored = []
        for it in docs:
            tk = toks[it["document_id"]]
            s = sum(math.log(1 + N / (1 + df[t])) * min(c, 2) for t, c in q.items() if t in tk)
            if it["metadata"].get("kind") == "feedback" and it["metadata"].get("verdict") == "confirmed":
                s *= 1.25
            if s > 0:
                scored.append((s, it))
        scored.sort(key=lambda x: -x[0])
        top = scored[0][0] if scored else 1
        return [MemoryItem(text=it["content"], document_id=it["document_id"], metadata=it["metadata"],
                           tags=it.get("tags", []), score=s / top, when=it.get("timestamp"))
                for s, it in scored[:limit]]

    async def stats(self):
        kinds = Counter(i["metadata"].get("kind") for i in self.items.values())
        return {"backend": "local", "memories": len(self.items), **{f"n_{k}": v for k, v in kinds.items()}}


class HindsightMemory(BaseMemory):
    name = "hindsight"

    def __init__(self):
        from hindsight_client import Hindsight  # imported lazily so local mode needs no package
        self.bank = config.HINDSIGHT_BANK
        self.client = Hindsight(base_url=config.HINDSIGHT_BASE_URL, api_key=config.HINDSIGHT_API_KEY or None)
        self._ready = False

    async def setup(self):
        if self._ready:
            return
        try:
            await self.client.acreate_bank(
                bank_id=self.bank,
                retain_mission=(
                    "This bank is the long-term memory of a CI/CD reliability agent. Extract facts about: which "
                    "service failed or succeeded, environment, change type, weekday, author, files changed, the error "
                    "signature and key error lines, the root cause, the exact fix that worked and who applied it, and "
                    "engineer feedback (confirmed/rejected suggestions). Keep commands, file paths and config keys verbatim."
                ),
                reflect_mission=(
                    "You are DeployMind, a release-engineering agent. Answer with concrete, evidence-backed guidance "
                    "drawn from past pipeline incidents; cite dates, services and fixes."
                ),
            )
        except Exception as e:  # bank may already exist / older server
            log.info("create_bank: %s", e)
        self._ready = True

    async def retain(self, items, background=False):
        await self.setup()
        payload = [{k: it[k] for k in ("content", "document_id", "metadata", "tags", "timestamp", "context")}
                   for it in items]
        for i in range(0, len(payload), 20):
            chunk = payload[i:i + 20]
            for attempt in range(4):
                try:
                    await self.client.aretain_batch(bank_id=self.bank, items=chunk, retain_async=background)
                    break
                except Exception as e:
                    if attempt == 3:
                        raise
                    wait = 2 ** attempt
                    log.warning("retain failed (%s); retrying in %ss", e, wait)
                    await asyncio.sleep(wait)

    async def delete_documents(self, ids):
        for i in ids:
            try:
                await self.client.documents.delete_document(self.bank, i)
            except Exception as e:
                log.info("delete %s: %s", i, e)

    async def recall(self, query, tags=None, tags_match="any", limit=12):
        await self.setup()
        kwargs = dict(bank_id=self.bank, query=query, budget="mid", max_tokens=4096)
        if tags:
            kwargs.update(tags=tags, tags_match=tags_match)
        for attempt in range(3):
            try:
                resp = await self.client.arecall(**kwargs)
                break
            except Exception as e:
                if attempt == 2:
                    log.error("recall failed: %s", e)
                    return []
                await asyncio.sleep(1.5 * (attempt + 1))
        out: list[MemoryItem] = []
        n = len(resp.results or [])
        for rank, r in enumerate(resp.results or []):
            meta = {k: str(v) for k, v in (r.metadata or {}).items()}
            when = r.occurred_start or r.mentioned_at
            out.append(MemoryItem(text=r.text, document_id=r.document_id, metadata=meta, tags=list(r.tags or []),
                                  score=1 - rank / max(n, 1), when=str(when) if when else meta.get("timestamp")))
        return out[: max(limit, 1) * 3]  # facts, not docs: caller dedupes by event

    async def stats(self):
        try:
            await self.setup()
            prof = await self.client.banks.get_agent_stats(self.bank)
            raw = prof.to_dict() if hasattr(prof, "to_dict") else {}
            data = {k: v for k, v in raw.items() if isinstance(v, (int, float, str))}
        except Exception as e:
            data = {"error": str(e)[:120]}
        return {"backend": "hindsight", "bank": self.bank, **data}


_memory: BaseMemory | None = None


def get_memory() -> BaseMemory:
    global _memory
    if _memory is None:
        if config.use_hindsight():
            try:
                _memory = HindsightMemory()
            except Exception as e:  # missing package etc.
                log.error("Hindsight unavailable (%s); falling back to local memory", e)
                _memory = LocalMemory()
        else:
            _memory = LocalMemory()
    return _memory


def dedupe_by_event(items: list[MemoryItem]) -> list[MemoryItem]:
    """Hindsight returns several extracted facts per retained event; collapse to one per event."""
    seen: dict[str, MemoryItem] = {}
    for it in items:
        key = it.document_id or it.event_id or it.text[:60]
        if key not in seen:
            seen[key] = it
        else:
            seen[key].text += "\n" + it.text if it.text not in seen[key].text else ""
    return list(seen.values())
