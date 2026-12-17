"""
Groq (OpenAI-compatible) client with the defensive handling the hackathon brief asks for:
  * retries with backoff on 429 / 5xx / network errors
  * `tool_use_failed` (model emitted a malformed function call) -> retry, then fall back to a
    tool-less call so the user still gets an answer
  * JSON-mode responses are parsed leniently (code fences, leading prose) and re-asked once
  * primary model -> fallback model
If no GROQ_API_KEY is configured, `available()` is False and callers use rule-based fallbacks.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import httpx

from . import config

log = logging.getLogger("deploymind.llm")


class LLMError(RuntimeError):
    pass


def available() -> bool:
    return bool(config.GROQ_API_KEY)


async def _post(payload: dict, timeout: float = 60) -> dict:
    headers = {"Authorization": f"Bearer {config.GROQ_API_KEY}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(f"{config.GROQ_BASE_URL}/chat/completions", headers=headers, json=payload)
    if r.status_code >= 400:
        try:
            err = r.json().get("error", {})
        except Exception:
            err = {"message": r.text[:300]}
        raise LLMError(f"{r.status_code}:{err.get('code') or err.get('type')}:{err.get('message', '')[:300]}")
    return r.json()


def _retryable(e: Exception) -> bool:
    s = str(e)
    return isinstance(e, (httpx.TransportError, httpx.TimeoutException)) or s.startswith(("429", "500", "502", "503", "504")) \
        or "tool_use_failed" in s or "json_validate_failed" in s or "output_parse_failed" in s


async def chat(messages: list[dict], *, tools: list[dict] | None = None, json_mode: bool = False,
               temperature: float = 0.2, max_tokens: int = 1400) -> dict:
    """Return the assistant message dict. Raises LLMError after exhausting retries/fallbacks."""
    if not available():
        raise LLMError("no GROQ_API_KEY")
    models = [config.GROQ_MODEL] + ([config.GROQ_FALLBACK_MODEL] if config.GROQ_FALLBACK_MODEL else [])
    last: Exception | None = None
    for model in models:
        use_tools = tools
        for attempt in range(4):
            payload: dict[str, Any] = dict(model=model, messages=messages, temperature=temperature,
                                           max_tokens=max_tokens)
            if use_tools:
                payload.update(tools=use_tools, tool_choice="auto")
            if json_mode and not use_tools:
                payload["response_format"] = {"type": "json_object"}
            if model.startswith("openai/gpt-oss"):
                payload["reasoning_effort"] = "low"
            try:
                data = await _post(payload)
                return data["choices"][0]["message"]
            except Exception as e:  # noqa: BLE001
                last = e
                log.warning("LLM %s attempt %d failed: %s", model, attempt + 1, e)
                if "tool_use_failed" in str(e) and attempt >= 1:
                    use_tools = None  # degrade gracefully: answer without function calling
                if not _retryable(e):
                    break
                await asyncio.sleep(min(8, 0.8 * 2 ** attempt))
    raise LLMError(str(last))


def parse_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if m:
            return json.loads(m.group(0))
        raise


async def chat_json(messages: list[dict], **kw) -> dict:
    msg = await chat(messages, json_mode=True, **kw)
    try:
        return parse_json(msg.get("content", ""))
    except Exception:
        fix = messages + [msg, {"role": "user", "content": "That was not valid JSON. Reply with ONLY the JSON object."}]
        msg2 = await chat(fix, json_mode=True, **kw)
        return parse_json(msg2.get("content", ""))
