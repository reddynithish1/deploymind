@echo off
REM One-command start (Windows)
cd /d %~dp0
if not exist .venv python -m venv .venv
call .venv\Scripts\activate
pip install -q -r requirements.txt
if not exist .env copy .env.example .env
if not exist data\history.json python data\generate_history.py
echo Open http://localhost:8000
uvicorn backend.main:app --port 8000 --reload
