"""
Verify your keys before the demo:  python scripts/check_setup.py
Checks Hindsight (create bank, retain, recall) and Groq (one chat call + one tool call).
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config, llm  # noqa: E402


async def check_hindsight():
    if not config.use_hindsight():
        print("[hindsight] SKIPPED - no HINDSIGHT_API_KEY in .env (app will use local memory)")
        return
    from backend.memory import HindsightMemory
    m = HindsightMemory()
    m.bank = config.HINDSIGHT_BANK + "-selftest"
    t = time.time()
    await m.retain([dict(content="DeployMind self-test: payments-service deploy on Friday failed with KeyError STRIPE_WEBHOOK_SECRET; "
                                 "fixed by syncing the secret to Vault prod.", document_id="selftest-1",
                         metadata={"kind": "selftest"}, tags=["kind:selftest"], timestamp=None, context="self test")])
    res = await m.recall("why did the payments deploy fail?")
    ok = any("STRIPE" in r.text.upper() or "vault" in r.text.lower() for r in res)
    print(f"[hindsight] {'OK' if ok else 'WARN'} - retain+recall in {time.time() - t:.1f}s, {len(res)} facts recalled "
          f"(bank '{m.bank}', base {config.HINDSIGHT_BASE_URL})")
    for r in res[:3]:
        print("            -", r.text[:110])


async def check_groq():
    if not llm.available():
        print("[groq] SKIPPED - no GROQ_API_KEY in .env (app will use rule-based answers)")
        return
    t = time.time()
    msg = await llm.chat([{"role": "user", "content": "Reply with the word pong."}], max_tokens=20)
    print(f"[groq] OK - {config.GROQ_MODEL} replied '{(msg.get('content') or '').strip()[:30]}' in {time.time() - t:.1f}s")
    tool = [{"type": "function", "function": {"name": "risk_check", "description": "risk",
             "parameters": {"type": "object", "properties": {"service": {"type": "string"}}, "required": ["service"]}}}]
    msg = await llm.chat([{"role": "user", "content": "Check deploy risk for payments-service."}], tools=tool, max_tokens=200)
    print(f"[groq] tool calling: {'OK' if msg.get('tool_calls') else 'model answered without a tool (fallback path works)'}")


async def main():
    for fn in (check_hindsight, check_groq):
        try:
            await fn()
        except Exception as e:  # noqa: BLE001
            print(f"[{fn.__name__[6:]}] FAILED - {type(e).__name__}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
