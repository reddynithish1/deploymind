# DeployMind — demo script (about 2 minutes live, 60-second video cut)

**Before you go on stage**
1. `python scripts/check_setup.py` shows Hindsight OK and Groq OK.
2. History is seeded (`python scripts/seed_memory.py`, done at least 10 minutes earlier).
3. Open http://localhost:8000 and click **Reset demo** (clears only live-demo memories, not history).
4. Memory toggle **ON**.

---

### 0:00 — The problem (10 s)
"On-call engineers re-debug the same pipeline failures every month. The fix lives in someone's head or a dead Slack thread. DeployMind is a CI/CD agent with long-term memory. It remembers every build, deploy, failure and fix through Hindsight."

Point at the left timeline: *46 weeks, 648 runs, 80 failures, all retained in Hindsight.*

### 0:10 — Run 1: generic (15 s)
Click **RUN 1** (checkout-service, `FEATURE_FLAGS_URL` missing).
→ "NEW PATTERN, confidence 30%. It has never seen this, so it says so honestly and gives generic advice."
In *Close the loop*, the fix is pre-filled. Click **Resolve & retain**. Toast: *Fix retained to memory*.

### 0:25 — Run 2: it remembers (20 s)
Click **RUN 2** (a *different* service, a *different* variable).
→ "SEEN BEFORE. It recalled the checkout incident from 10 seconds ago, mapped it to `SENDGRID_API_KEY`, and gave our team's actual fix: the ConfigMap path and the env-parity CI check." Scroll to *Recalled from Hindsight memory*.
Click **👍 Confirm**. "That feedback is now a memory too."

### 0:45 — Run 3: it gets better (15 s)
Click **RUN 3** (same mistake reaches production).
→ Confidence about 90%, two incidents plus confirmed feedback. Point at the **Learning curve** panel: 30 → 65 → 90.

### 1:00 — Memory off vs on (15 s)
Click **Compare memory off vs on**. Left: generic. Right: specific, cited, verified.
"Same model, same prompt. The only difference is Hindsight."

### 1:15 — Pre-deploy risk (25 s)
Right panel: payments-service · config · production · **Friday** → **Get risk briefing**.
→ "**69, HIGH: this change pattern failed 4 of the last 6 times.** The squares are the actual outcomes recalled from memory. Three different root causes, and here is what fixed each one."
Optional: switch to Thursday or staging to show the score drop.

### 1:40 — Chat (15 s)
*Ask DeployMind* → "How did we fix the search-service Docker OOM?" Show the tool trace (`search_memory → …`).

### 1:55 — Close (5 s)
"It plugs into any GitHub Actions pipeline with one workflow step. Every run makes it smarter."

---

## Judging-criteria cheat sheet
- **Innovation (30%)**: a memory of *outcomes* used before the deploy, not just a log-summarising chatbot. Risk is computed from recalled history.
- **Hindsight (25%)**: retain on every run, fix and feedback; recall at failure and pre-deploy; tags plus metadata; a measurable learning curve; memory off/on toggle.
- **Technical (20%)**: retries and fallbacks for function-calling errors, an end-to-end test, webhook HMAC, no future leakage in recall.
- **UX (15%)**: one screen showing timeline, incident, risk and learning curve, with a scripted story.
- **Impact (10%)**: drop-in GitHub Actions workflow; MTTR and rollback reduction.
