"""Central configuration, read from environment / .env."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
import certifi
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

DATA_DIR = ROOT / "data"
HISTORY_FILE = DATA_DIR / "history.json"
LIVE_EVENTS_FILE = DATA_DIR / "live_events.json"
LOCAL_MEMORY_FILE = DATA_DIR / "local_memory.json"
FRONTEND_DIR = ROOT / "frontend"

HINDSIGHT_API_KEY = os.getenv("HINDSIGHT_API_KEY", "").strip()
HINDSIGHT_BASE_URL = os.getenv("HINDSIGHT_BASE_URL", "https://api.hindsight.ai").strip()
HINDSIGHT_BANK = os.getenv("HINDSIGHT_BANK", "deploymind-acme").strip()

# "hindsight" | "local" | "auto" (hindsight when a key or a self-hosted URL is configured)
MEMORY_BACKEND = os.getenv("MEMORY_BACKEND", "auto").strip().lower()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "qwen/qwen3-32b").strip()

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_WEBHOOK_SECRET = os.getenv("GITHUB_WEBHOOK_SECRET", "").strip()
GITHUB_COMMENT_ON_FAILURE = os.getenv("GITHUB_COMMENT_ON_FAILURE", "false").lower() == "true"


def use_hindsight() -> bool:
    if MEMORY_BACKEND == "local":
        return False
    if MEMORY_BACKEND == "hindsight":
        return True
    return bool(HINDSIGHT_API_KEY) or "localhost" in HINDSIGHT_BASE_URL
