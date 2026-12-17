"""Pipeline event log (timeline). Hindsight holds the *memory*; this holds the raw record for the UI."""
from __future__ import annotations

import json
import threading

from . import config


class EventStore:
    def __init__(self):
        self._lock = threading.Lock()
        self.history: list[dict] = json.loads(config.HISTORY_FILE.read_text()) if config.HISTORY_FILE.exists() else []
        self.live: list[dict] = json.loads(config.LIVE_EVENTS_FILE.read_text()) if config.LIVE_EVENTS_FILE.exists() else []
        self.feedback: list[dict] = []
        for e in self.live:
            self.feedback.extend(e.get("feedback", []))

    def _save(self):
        config.LIVE_EVENTS_FILE.write_text(json.dumps(self.live, indent=1))

    def all(self) -> list[dict]:
        return self.history + self.live

    def get(self, event_id: str) -> dict | None:
        for e in reversed(self.all()):
            if e["id"] == event_id:
                return e
        return None

    def add_live(self, ev: dict) -> dict:
        with self._lock:
            ev.setdefault("source", "live")
            self.live.append(ev)
            self._save()
        return ev

    def update(self, event_id: str, **fields) -> dict | None:
        with self._lock:
            for e in self.live:
                if e["id"] == event_id:
                    e.update(fields)
                    self._save()
                    return e
        return None

    def add_feedback(self, event_id: str, fb: dict):
        with self._lock:
            self.feedback.append(fb)
            for e in self.live:
                if e["id"] == event_id:
                    e.setdefault("feedback", []).append(fb)
            self._save()

    def reset_live(self) -> list[str]:
        with self._lock:
            ids = [e["id"] for e in self.live] + [f["id"] for f in self.feedback]
            self.live, self.feedback = [], []
            self._save()
        return ids

    def query(self, service: str | None = None, only_failures: bool = False, limit: int = 200) -> list[dict]:
        evs = self.all()
        if service:
            evs = [e for e in evs if e["service"] == service]
        if only_failures:
            evs = [e for e in evs if e["status"] != "success"]
        evs = sorted(evs, key=lambda e: e["timestamp"], reverse=True)
        return evs[:limit]


store = EventStore()
