# Content deliverables — drafts to personalise

The hackathon requires an **Article, a Social Media post and a Video** from every team member. Check the official content guide for exact requirements (hashtags, tags, length), and rewrite these drafts in your own voice so each member's version is different.

---

## 1. LinkedIn / X post

> Our CI pipeline kept failing the same way, and nobody remembered how we fixed it last time.
>
> So for #HackWithHyderabad 4.0 I built **DeployMind**: a CI/CD agent with long-term memory, powered by @Hindsight (Vectorize).
>
> 🧠 It retains every build, deploy, failure, fix and rollback from GitHub Actions
> 🔁 When a build breaks: "Seen this before. Here's the fix that worked."
> 🚦 Before a deploy: "This change pattern failed 4 of the last 6 times."
> 👍 Engineers confirm or reject suggestions, and it learns from that
>
> Run 1: generic advice, 30% confidence. Run 3: specific, cited, 90%. Same model; the only difference is memory.
>
> Stack: Hindsight Cloud · Groq (gpt-oss-120b) · FastAPI · Preact
> Repo: <link> · Demo: <link>
>
> #AIagents #DevOps #Hindsight #Groq #buildinpublic

## 2. Article outline (Medium / Hashnode / dev.to, about 900 words)

**Title:** *I gave my CI pipeline a memory, and it started predicting failures*

1. **The pain.** A Friday config push fails. Someone says "this happened before…" and nobody remembers the fix.
2. **Why stateless AI doesn't help.** Paste the log into a chatbot and you get generic advice. It knows nothing about *your* repo's history.
3. **The idea.** An agent that remembers outcomes, using retain and recall at the two moments that matter (failure and pre-deploy).
4. **How Hindsight is used.** Narrative memories plus metadata and tags; `document_id` updates when a fix is recorded; feedback as memories; tag-filtered recall for risk scoring. Include a code snippet of `retain` and `recall`.
5. **Making it robust.** Groq function-calling errors → retry → tool-less fallback → rules. JSON repair. No future leakage.
6. **Data matters.** How I generated 46 weeks of realistic pipeline history with recurring failure patterns.
7. **Results.** Learning-curve screenshot (30 → 65 → 90), memory-off vs memory-on screenshot, the "4 of last 6" risk card.
8. **What's next.** GitHub App, required status check, Slack briefings.

## 3. Video (60–90 s): shot list
| Time | Visual | Voice-over |
|---|---|---|
| 0–8 s | Red pipeline in GitHub Actions | "Same failure, third time this quarter. Who fixed it last time?" |
| 8–20 s | DeployMind timeline + Run 1 | "DeployMind remembers every run. This failure is new, so it's honest: generic advice." |
| 20–35 s | Resolve → Run 2 recall | "We record the fix once. Next time, on a different service, it recalls it instantly." |
| 35–45 s | Run 3 + learning curve | "Confirmed feedback makes it more confident: 30, 65, 90." |
| 45–55 s | Memory off vs on | "Same model. Memory is the difference." |
| 55–70 s | Friday risk card | "Before you deploy: this pattern failed 4 of the last 6 times. Here's what to check." |
| 70–80 s | Logo + repo link | "DeployMind, built on Hindsight." |

Record with OBS or Loom at 1080p, browser zoom 110%, and use the same seeded data as the live demo.
