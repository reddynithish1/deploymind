#!/usr/bin/env bash
# One-command start (macOS/Linux)
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || cp .env.example .env
[ -f data/history.json ] || python data/generate_history.py
echo "Open http://localhost:8000"
uvicorn backend.main:app --port 8000 --reload
