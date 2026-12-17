# DeployMind — the CI/CD agent that remembers

> *"The last 3 times someone touched `payments-service` config on a Friday, the deploy failed. Here is what fixed it each time."*

DeployMind watches a GitHub Actions pipeline and **remembers every build, deploy, failure, config change, fix and rollback** using [Hindsight](https://hindsight.vectorize.io) memory. It uses that memory at the two moments that cost engineering teams the most:

1. **When a build fails**: *"Seen this before. Root cause was X; this is the exact fix that worked, applied by @arjun in 18 min."*
2. **Before a deploy**: *"This change pattern failed 4 of the last 6 times. Here is what broke each time and how to pre-empt it."*

Every time an engineer **confirms or rejects** a suggestion, or records the real fix, that outcome is retained too. Advice gets measurably better from one interaction to the next, so Interaction 20 is far better than Interaction 1.

Built for **HackWithHyderabad 4.0 — AI Agents That Learn Using Hindsight** (Engineering & DevOps → *DevOps Pipeline Agent*).

![DeployMind UI](docs/screenshot.png)

---

## Why it matters

- On-call engineers re-debug the same failures because the knowledge lives in someone's head or a closed Slack thread.
- Risky change patterns (Friday config pushes, hot-table migrations, major dependency bumps) are known *tribally* but not *systematically*.
- Generic AI assistants give generic advice. Without memory they cannot tell you *what happened in this repo last time*.

**Would a team pay $50/month for this?** One avoided production rollback pays for years of it.

---

## How Hindsight memory is used (the core of the project)

| Moment | Hindsight call | What is stored / asked |
|---|---|---|
| Every pipeline run (success **and** failure) | `retain` | Natural-language narrative of the run + `metadata` (service, env, status, change_type, weekday, author, signature) + `tags` (`service:*`, `change:*`, `day:*`, `status:*`, `sig:*`) + event `timestamp`. `document_id` = run id. |
| Engineer records the real fix | `retain` (same `document_id`) | The run memory is **updated** with root cause, fix, who fixed it, time-to-fix |
| Engineer confirms/rejects advice | `retain` | Feedback memory: *"Engineer CONFIRMED fix X for MISSING_ENV_VAR on notification-service"* (tag `kind:feedback`, `verdict:*`) |
| Build fails | `recall` | Semantic recall on service + stage + error fingerprint + log tail, plus a second `recall` filtered to `kind:feedback`. Only memories older than the failure are used. |
| Before deploy | `recall` with `tags=[service:X, change:Y]`, `tags_match="all_strict"` | Outcomes of similar past changes → **risk score is computed from recalled memories** ("failed 4 of last 6") + the fixes that worked for each cause |
| Chat | `recall` via tool calling | "How did we fix the search OOM?" / "Is a Friday payments config push risky?" |

The bank is created with a `retain_mission` that tells Hindsight's extractor to keep commands, file paths and config keys verbatim. That is what makes the recalled fixes copy-pasteable.

### The learning arc (shown live in the UI's *Learning curve* panel)

| Interaction | What happens | Confidence |
|---|---|---|
| Run 1 — `checkout-service` staging boot crash (`FEATURE_FLAGS_URL` missing) | New pattern → honest, generic advice | ~30% |
| *engineer records the fix* | retained | |
| Run 2 — `notification-service` (`SENDGRID_API_KEY` missing) | **Recalls Run 1** across services, adapts the fix to the new variable | ~65% |
| *engineer clicks 👍 Confirm* | feedback retained | |
| Run 3 — same mistake reaches **production** | Recalls both incidents + confirmed feedback | ~90% |
| *Compare memory off vs on* | side-by-side: generic vs specific | 30% vs 90% |

---

## Architecture

```
GitHub Actions ──(webhook / final CI step)──►  FastAPI  ──retain/recall──►  Hindsight Cloud (memory bank)
                                                 │  ▲
                        React (Preact) UI ◄──────┘  └── Groq openai/gpt-oss-120b (JSON mode + tool calling,
                        timeline · incident · chat · risk · learning curve)     retries, model fallback, rule-based fallback)
```

```
backend/
  main.py        FastAPI routes (UI API, /api/ingest + /api/predeploy for CI, /webhooks/github)
  agent.py       diagnose() · risk_briefing() · resolve() · record_feedback() · tool-calling chat
  memory.py      Hindsight backend (+ offline LocalMemory with the same interface)
  llm.py         Groq client: retries, tool_use_failed → tool-less fallback, lenient JSON, fallback model
  signatures.py  log fingerprinting (MISSING_ENV_VAR, DOCKER_BUILD_OOM_137, …) + memory-less generic advice
  github.py      fetch failed-job logs, changed files, commit comments
  scenarios.py   scripted live failures for the demo story
data/generate_history.py   46 weeks · 648 runs · 80 failures with real-looking stack traces and recurring patterns
scripts/seed_memory.py     load history into the Hindsight bank
scripts/check_setup.py     verify Hindsight + Groq keys
frontend/index.html        single-page UI (no build step; libraries vendored for offline demos)
tests/test_flow.py         end-to-end test of the whole demo story
```

### Edge cases handled
- Groq `tool_use_failed` / 429 / 5xx → exponential backoff → tool-less retry → fallback model → rule-based answer. The demo never dead-ends.
- Malformed JSON from the model (code fences, prose) → lenient parse → one corrective re-ask.
- Hindsight returns several facts per event → de-duplicated by `document_id` before counting outcomes.
- Recall never uses memories newer than the failure being diagnosed.
- Webhook HMAC verification (`X-Hub-Signature-256`), log zip handling, timestamp stripping.
- No keys? The app runs fully offline on local memory, so a venue Wi-Fi failure can't kill the demo.

---

## Quick start

```bash
cd deploymind
npm start                       # sets up Python venv + deps, starts the server, opens http://127.0.0.1:8000
# add HINDSIGHT_API_KEY and GROQ_API_KEY to .env, then:
npm run check                   # verify keys
npm run seed                    # load 46 weeks of history into Hindsight
```
Requires Node 16+ and Python 3.10+ (macOS: `brew install python@3.12`).

Manual steps:
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/check_setup.py           # verifies Hindsight + Groq
python scripts/seed_memory.py           # retains ~440 historical runs into your bank (async; allow a few minutes)
uvicorn backend.main:app --port 8000
pytest -q                               # offline end-to-end test
```

Without keys the app starts on **local memory** and auto-loads the history, which is useful for UI work. For judging, run with Hindsight.

### Connect a real GitHub Actions pipeline
- **Option A (simplest):** copy `.github/workflows/deploymind-example.yml` into the repo you want to watch. It posts every run to `/api/ingest` and writes DeployMind's diagnosis and pre-deploy risk into the job summary.
- **Option B:** repository webhook → `https://<tunnel>/webhooks/github`, event *Workflow runs*, secret = `GITHUB_WEBHOOK_SECRET`. Set `GITHUB_TOKEN` (actions:read, contents:read) so DeployMind can pull failed-job logs.

Expose localhost with `ngrok http 8000` or `cloudflared tunnel --url http://localhost:8000`.

---

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/simulate/{scenario}` | Trigger a scripted failure (retain + diagnose) |
| POST | `/api/events/{id}/diagnose?memory_on=` | Recall + diagnose |
| POST | `/api/events/{id}/compare` | Memory off vs on, side by side |
| POST | `/api/events/{id}/resolve` | Record the real fix (retain) |
| POST | `/api/events/{id}/feedback` | Confirm / reject the suggestion (retain) |
| POST | `/api/risk` | Pre-deploy risk briefing from memory |
| POST | `/api/chat` | Tool-calling agent over memory |
| POST | `/api/ingest`, `/api/predeploy` | CI integration endpoints (return Markdown for the job summary) |
| POST | `/webhooks/github` | GitHub `workflow_run` webhook |
| GET | `/api/timeline`, `/api/insights`, `/api/status` | UI data |

Interactive docs: `http://localhost:8000/docs`.

## Data
`data/history.json` is synthetic but realistic: 9 services, 11 engineers, 46 weeks (Jan–Dec 2026), and 7 recurring failure patterns with genuine-looking logs (pydantic `ValidationError`s, `ExternalSecret` sync errors, Helm schema errors, Alembic `LockNotAvailable`, Node heap OOM exit 137, PyJWT import breaks, JVM `OOMKilled`, nginx upstream timeouts). Regenerate with `python data/generate_history.py --seed 1218`.

## Roadmap
GitHub App with PR comments and a required "deploymind/risk" status check · Slack on-call briefings · Hindsight mental models per service ("payments-service release playbook") · multi-repo banks per team.
