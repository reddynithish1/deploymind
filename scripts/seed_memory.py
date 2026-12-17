"""
Load the synthetic 46-week pipeline history into memory (Hindsight bank or local fallback).

  python scripts/seed_memory.py               # failures + risky change types + 35% of routine successes
  python scripts/seed_memory.py --all         # every event
  python scripts/seed_memory.py --dry-run     # show what would be retained

Hindsight extracts facts with an LLM on retain, so seeding runs asynchronously on the server.
Give it a few minutes, then check the bank in https://ui.hindsight.vectorize.io.
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402
from backend.memory import event_to_memory, get_memory  # noqa: E402

import json  # noqa: E402


def select(events, take_all: bool, success_rate: float):
    rng = random.Random(7)
    out = []
    for e in events:
        risky = e["change_type"] in ("config", "migration", "deps", "infra")
        if take_all or e["status"] != "success" or risky or rng.random() < success_rate:
            out.append(e)
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--success-rate", type=float, default=0.35)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sync", action="store_true", help="wait for Hindsight extraction (slower)")
    a = ap.parse_args()
    events = json.loads(config.HISTORY_FILE.read_text())
    chosen = select(events, a.all, a.success_rate)
    items = [event_to_memory(e) for e in chosen]
    mem = get_memory()
    print(f"backend={mem.name}  bank={config.HINDSIGHT_BANK}  events={len(events)}  retaining={len(items)} "
          f"(failures={sum(e['status'] != 'success' for e in chosen)})")
    if a.dry_run:
        print(items[0]["content"][:800])
        return
    for i in range(0, len(items), 40):
        await mem.retain(items[i:i + 40], background=not a.sync)
        print(f"  retained {min(i + 40, len(items))}/{len(items)}")
    print("done. Hindsight processes async retains in the background - allow a few minutes before demoing.")


if __name__ == "__main__":
    asyncio.run(main())
