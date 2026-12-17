"""
Generate ~46 weeks of realistic, synthetic CI/CD history for DeployMind.

Deterministic (seeded) so the demo numbers are stable. No LLM needed.
Output: data/history.json  (list of pipeline events, oldest first)

Recurring failure patterns baked in (so memory has something real to learn):
  P1  payments-service config changes on FRIDAYS to production fail ~75% of the time
      (3 different root causes, each with its own fix)
  P2  orders-service flaky integration test (race condition) until it is fixed in week 31
  P3  inventory-service DB migrations hit lock timeouts in production
  P4  search-service Docker build OOM (exit 137) after dependency bumps
  P5  auth-service PyJWT upgrade breaks imports
  P6  ledger-service JVM heap changes -> OOMKilled / readiness probe failures -> rollback
  P7  api-gateway timeout config -> 502s after deploy -> rollback

Deliberately NOT in history: "new setting added but env var missing in the target
environment". That is the live demo pattern, so Run 1 starts with no memory of it.

Usage:  python data/generate_history.py [--weeks 46] [--seed 1218]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
OUT = Path(__file__).with_name("history.json")

SERVICES = {
    # service: (weight, language, change_type weights)
    "payments-service": (14, "python", {"code": 45, "config": 30, "deps": 10, "infra": 10, "migration": 5}),
    "checkout-service": (12, "python", {"code": 60, "config": 15, "deps": 15, "infra": 10}),
    "orders-service": (13, "python", {"code": 65, "config": 10, "deps": 10, "migration": 15}),
    "inventory-service": (9, "python", {"code": 50, "config": 10, "deps": 10, "migration": 30}),
    "auth-service": (8, "python", {"code": 55, "config": 15, "deps": 30}),
    "search-service": (8, "node", {"code": 55, "config": 10, "deps": 35}),
    "notification-service": (7, "python", {"code": 60, "config": 20, "deps": 20}),
    "ledger-service": (7, "java", {"code": 55, "config": 25, "infra": 20}),
    "api-gateway": (6, "nginx", {"config": 60, "infra": 40}),
}

AUTHORS = ["priya.sharma", "arjun.mehta", "rahul.verma", "sneha.reddy", "vikram.nair",
           "ananya.iyer", "karthik.rao", "meera.joshi", "dev.patel", "li.wei", "fatima.khan"]
ONCALL = ["arjun.mehta", "sneha.reddy", "karthik.rao", "li.wei"]

FILES = {
    "payments-service": {
        "code": ["src/payments/processor.py", "src/payments/refunds.py", "src/payments/webhooks/stripe.py", "src/payments/ledger_client.py"],
        "config": ["helm/payments-service/values-prod.yaml", "config/payments/retry.yaml", "config/payments/providers.yaml", "deploy/k8s/prod/externalsecret.yaml"],
        "deps": ["requirements.txt", "poetry.lock"],
        "infra": ["terraform/payments/rds.tf", "helm/payments-service/templates/deployment.yaml"],
        "migration": ["migrations/versions/0042_add_refund_reason.py"],
    },
    "checkout-service": {
        "code": ["src/checkout/cart.py", "src/checkout/pricing.py", "src/checkout/api/routes.py"],
        "config": ["config/checkout/settings.yaml", "deploy/k8s/staging/configmap.yaml"],
        "deps": ["requirements.txt"],
        "infra": ["helm/checkout-service/values.yaml"],
    },
    "orders-service": {
        "code": ["src/orders/reservation.py", "src/orders/state_machine.py", "src/orders/api/v2.py"],
        "config": ["config/orders/settings.yaml"],
        "deps": ["requirements.txt"],
        "migration": ["migrations/versions/0108_order_events_index.py"],
    },
    "inventory-service": {
        "code": ["src/inventory/stock.py", "src/inventory/sync_worker.py"],
        "config": ["config/inventory/settings.yaml"],
        "deps": ["requirements.txt"],
        "migration": ["migrations/versions/0077_stock_levels_add_warehouse_id.py", "migrations/versions/0078_idx_stock_sku.py"],
    },
    "auth-service": {
        "code": ["src/auth/tokens.py", "src/auth/oidc.py", "src/auth/middleware.py"],
        "config": ["config/auth/oidc_providers.yaml"],
        "deps": ["requirements.txt", "requirements.lock"],
    },
    "search-service": {
        "code": ["src/indexer/ingest.ts", "src/api/search.ts", "src/ranking/boost.ts"],
        "config": ["config/opensearch.json"],
        "deps": ["package.json", "package-lock.json"],
    },
    "notification-service": {
        "code": ["src/notify/email.py", "src/notify/sms.py", "src/notify/templates.py"],
        "config": ["config/notify/channels.yaml"],
        "deps": ["requirements.txt"],
    },
    "ledger-service": {
        "code": ["src/main/java/com/acme/ledger/PostingService.java", "src/main/java/com/acme/ledger/Reconciler.java"],
        "config": ["helm/ledger-service/values-prod.yaml", "src/main/resources/application-prod.yml"],
        "infra": ["helm/ledger-service/templates/deployment.yaml"],
    },
    "api-gateway": {
        "config": ["nginx/conf.d/upstreams.conf", "nginx/conf.d/timeouts.conf", "nginx/conf.d/ratelimit.conf"],
        "infra": ["terraform/gateway/alb.tf", "helm/api-gateway/values-prod.yaml"],
    },
}

COMMIT_MSGS = {
    "code": ["Refactor {m} handler", "Fix edge case in {m}", "Add metrics to {m}", "Handle timeout in {m}", "Improve {m} logging"],
    "config": ["Tune {m} retry policy", "Update {m} provider config", "Bump {m} pool size", "Rotate {m} webhook settings", "Adjust {m} rate limits"],
    "deps": ["Bump dependencies for {m}", "Upgrade {m} libraries (security patch)", "Renovate: update {m} lockfile"],
    "infra": ["Scale {m} replicas", "Adjust {m} resource limits", "Update {m} helm chart"],
    "migration": ["Add column to {m} schema", "Add index for {m} lookups", "Backfill {m} table"],
}

# ---------------------------------------------------------------- failure patterns
P1_CAUSES = [
    dict(
        sig="CONFIG_SCHEMA_VALIDATION",
        log="""Traceback (most recent call last):
  File "/app/src/payments/main.py", line 21, in <module>
    settings = Settings()
  File "/usr/local/lib/python3.11/site-packages/pydantic_settings/main.py", line 84, in __init__
    super().__init__(**__pydantic_self__._settings_build_values(values))
pydantic_core._pydantic_core.ValidationError: 1 validation error for Settings
retry.max_attempts
  Input should be a valid integer, unable to parse string as an integer [type=int_parsing, input_value='5 ', input_type=str]
---
Warning  BackOff  pod/payments-service-7d9c8b6f5-x2k4l  Back-off restarting failed container (CrashLoopBackOff)
Error: UPGRADE FAILED: release payments-service failed, and has been rolled back due to atomic being set: context deadline exceeded""",
        root="A typed setting in config/payments/retry.yaml was written as a quoted string with trailing whitespace ('5 '), so pydantic Settings refused to boot and pods crash-looped.",
        fix="Changed retry.max_attempts back to an unquoted integer, added a `yamllint` + `python -m payments.config.validate` step to the PR pipeline so config schema errors fail in CI instead of at deploy.",
    ),
    dict(
        sig="SECRET_NOT_SYNCED",
        log="""2026-..T16:41:07Z ERROR payments.webhooks.stripe Startup check failed
Traceback (most recent call last):
  File "/app/src/payments/webhooks/stripe.py", line 38, in verify_config
    secret = os.environ["STRIPE_WEBHOOK_SECRET"]
  File "/usr/local/lib/python3.11/os.py", line 679, in __getitem__
    raise KeyError(key) from None
KeyError: 'STRIPE_WEBHOOK_SECRET'
---
ExternalSecret payments-prod-secrets: SecretSyncedError: could not get secret data from provider: key "secret/payments/prod" property "STRIPE_WEBHOOK_SECRET_V2" not found
Readiness probe failed: HTTP probe failed with statuscode: 503""",
        root="Config change referenced a rotated secret key (STRIPE_WEBHOOK_SECRET_V2) that existed in Vault staging but had not been written to secret/payments/prod, so the ExternalSecret never synced in production.",
        fix="Wrote the key to Vault (`vault kv put secret/payments/prod STRIPE_WEBHOOK_SECRET_V2=...`), forced re-sync with `kubectl annotate externalsecret payments-prod-secrets force-sync=$(date +%s) --overwrite`, then re-ran the deploy. Added a pre-deploy check that diffs staging vs prod secret keys.",
    ),
    dict(
        sig="HELM_VALUES_INDENTATION",
        log="""Error: UPGRADE FAILED: error validating "": error validating data: ValidationError(Deployment.spec.template.spec.containers[0]): unknown field "envFrom" in io.k8s.api.core.v1.Container.env
helm.go:84: [debug] error validating data
---
##[error]Process completed with exit code 1.""",
        root="values-prod.yaml edit shifted the `envFrom` block one indentation level into `env`, producing an invalid Deployment manifest.",
        fix="Reverted the indentation in helm/payments-service/values-prod.yaml and added `helm template ... | kubeconform -strict` to CI so manifest errors are caught before the deploy job.",
    ),
]

P2 = dict(
    sig="FLAKY_TEST_CONCURRENT_RESERVATION",
    log="""tests/integration/test_checkout_flow.py::test_concurrent_reservation FAILED                [ 63%]
=================================== FAILURES ===================================
_________________________ test_concurrent_reservation __________________________
    def test_concurrent_reservation(db, client):
        results = run_parallel(lambda: client.post("/v2/orders/reserve", json=payload), n=8)
>       assert db.count_reservations(sku="SKU-88213") == 1
E       AssertionError: assert 2 == 1
E        +  where 2 = <bound method TestDB.count_reservations ...>(sku='SKU-88213')
tests/integration/test_checkout_flow.py:142: AssertionError
------------------------------ Captured log call -------------------------------
WARNING  orders.reservation:reservation.py:77 could not serialize access due to concurrent update
=========================== short test summary info ============================
FAILED tests/integration/test_checkout_flow.py::test_concurrent_reservation - AssertionError: assert 2 == 1
==================== 1 failed, 412 passed, 3 skipped in 184.22s ===================""",
    root="Race condition: reservation used SELECT then INSERT without a row lock, and the integration test DB fixture shares state between parallel workers, so the test fails intermittently (~1 in 5 runs). Not caused by the commit under test.",
    fix_rerun="Re-ran the job; it passed on retry. No code change.",
    fix_final="Permanent fix: reservation now uses `SELECT ... FOR UPDATE SKIP LOCKED`, and the test fixture wraps each test in its own transaction (PR #2291). Flake rate dropped to ~0.",
)

P3 = dict(
    sig="MIGRATION_LOCK_TIMEOUT",
    log="""INFO  [alembic.runtime.migration] Running upgrade 0076 -> 0077, stock_levels add warehouse_id
Traceback (most recent call last):
  File "/usr/local/lib/python3.11/site-packages/sqlalchemy/engine/base.py", line 1969, in _exec_single_context
    self.dialect.do_execute(
psycopg2.errors.LockNotAvailable: canceling statement due to lock timeout
[SQL: ALTER TABLE stock_levels ADD COLUMN warehouse_id UUID NOT NULL DEFAULT gen_random_uuid()]
(Background on this error at: https://sqlalche.me/e/20/e3q8)
##[error]Migration job inventory-migrate-4f2a failed: BackoffLimitExceeded""",
    root="ALTER TABLE on the hot `stock_levels` table needed an ACCESS EXCLUSIVE lock while the sync worker held long-running transactions; the 5s lock_timeout was hit during peak traffic.",
    fix="Split the migration: add nullable column first, backfill in batches of 5k rows, then add NOT NULL; create indexes with CREATE INDEX CONCURRENTLY; ran it during the 02:00-04:00 IST low-traffic window with the sync worker paused.",
)

P4 = dict(
    sig="DOCKER_BUILD_OOM_137",
    log="""#14 [build 6/8] RUN npm run build
#14 41.82 <--- Last few GCs --->
#14 41.82 [38:0x5f1c2a0]    40188 ms: Mark-Compact 2014.6 (2082.3) -> 2011.9 (2083.1) MB, 1622.12 / 0.00 ms  (average mu = 0.110) allocation failure
#14 41.83 FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory
#14 ERROR: process "/bin/sh -c npm run build" did not complete successfully: exit code: 137
------
ERROR: failed to solve: process "/bin/sh -c npm run build" did not complete successfully: exit code: 137
##[error]Process completed with exit code 1.""",
    root="Dependency bump pulled a larger TypeScript toolchain; the build exceeded Node's default heap and the 7GB GitHub-hosted runner killed it (exit 137 = OOM).",
    fix="Set `NODE_OPTIONS=--max-old-space-size=4096` in the Dockerfile build stage and moved the job to the `ubuntu-latest-4-cores` larger runner; enabled BuildKit cache for node_modules.",
)

P5 = dict(
    sig="PYJWT_IMPORT_ERROR",
    log="""ImportError while loading conftest '/home/runner/work/auth-service/auth-service/tests/conftest.py'.
tests/conftest.py:9: in <module>
    from auth.tokens import issue_token
src/auth/tokens.py:4: in <module>
    from jwt import PyJWKClient, InvalidAudienceError
E   ImportError: cannot import name 'InvalidAudienceError' from 'jwt' (/opt/hostedtoolcache/Python/3.11.9/x64/lib/python3.11/site-packages/jwt/__init__.py)
##[error]Process completed with exit code 4.""",
    root="Renovate bumped PyJWT across a major version; exception classes moved to jwt.exceptions and the unpinned transitive dependency broke imports.",
    fix="Pinned `PyJWT==2.8.0` in requirements.lock and changed imports to `from jwt.exceptions import InvalidAudienceError`; added auth-service to Renovate's 'major updates need manual review' group.",
)

P6 = dict(
    sig="JVM_OOMKILLED_READINESS",
    log="""Warning  Unhealthy  pod/ledger-service-6b7f9d4c8-q8m2n  Readiness probe failed: HTTP probe failed with statuscode: 503
Warning  BackOff    pod/ledger-service-6b7f9d4c8-q8m2n  Back-off restarting failed container
    State:          Terminated
      Reason:       OOMKilled
      Exit Code:    137
    Limits:   memory: 2Gi
    JAVA_TOOL_OPTIONS: -Xmx2g -XX:+UseG1GC
deployment "ledger-service" exceeded its progress deadline
##[error]Rollout failed, executing automatic rollback to revision 41""",
    root="JVM -Xmx was raised to 2g while the container memory limit stayed at 2Gi; heap + metaspace + threads exceeded the limit and the kernel OOM-killed the pod.",
    fix="Rolled back, then switched to `-XX:MaxRAMPercentage=75` instead of a fixed -Xmx and raised the memory limit to 3Gi; added a CI policy check that container limit >= 1.3x heap.",
)

P7 = dict(
    sig="GATEWAY_502_UPSTREAM_TIMEOUT",
    log="""2026/..: [error] 31#31: *88213 upstream timed out (110: Connection timed out) while reading response header from upstream, client: 10.12.4.18, server: api.acme.in, request: "POST /v2/checkout/confirm HTTP/1.1", upstream: "http://10.20.1.44:8080/v2/checkout/confirm"
synthetic-check checkout_confirm_p95: FAILED (502 rate 7.8% > 1% SLO)
##[error]Post-deploy smoke test failed, rolling back api-gateway to previous release""",
    root="timeouts.conf lowered proxy_read_timeout to 5s globally; checkout confirm calls payments synchronously and its p99 is ~6.5s, so the gateway returned 502s.",
    fix="Rolled back; reintroduced a per-location `proxy_read_timeout 15s` for /v2/checkout/* and kept 5s elsewhere. Added the checkout synthetic check as a required post-deploy gate.",
)


def sha(rng: random.Random) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(7))


def pick_weighted(rng, mapping):
    keys = list(mapping)
    return rng.choices(keys, weights=[mapping[k] if not isinstance(mapping[k], tuple) else mapping[k][0] for k in keys])[0]


def build(weeks: int, seed: int):
    rng = random.Random(seed)
    start = datetime(2026, 1, 19, tzinfo=IST)  # a Monday
    events = []
    run_no = 3100
    p1_idx = 0
    for w in range(weeks):
        for d in range(5):  # Mon-Fri
            day = start + timedelta(weeks=w, days=d)
            n_runs = rng.choice([2, 2, 3, 3, 3, 4])
            # make sure payments gets a steady stream of Friday config changes for the pattern
            forced = []
            if d == 4 and w % 3 == 0:
                forced.append(("payments-service", "config"))
            for i in range(n_runs + len(forced)):
                if i < len(forced):
                    service, ctype = forced[i]
                else:
                    service = pick_weighted(rng, {k: v[0] for k, v in SERVICES.items()})
                    ctype = pick_weighted(rng, SERVICES[service][2])
                files_pool = FILES[service].get(ctype) or FILES[service][next(iter(FILES[service]))]
                files = rng.sample(files_pool, k=min(len(files_pool), rng.choice([1, 1, 2, 3])))
                hour = rng.choice([10, 11, 12, 14, 15, 16, 17, 18]) if d != 4 else rng.choice([14, 15, 16, 17, 18])
                ts = day.replace(hour=hour, minute=rng.randint(0, 59))
                env = "production" if rng.random() < 0.55 else "staging"
                if ctype == "migration" and service == "inventory-service":
                    env = "production" if rng.random() < 0.7 else "staging"
                author = rng.choice(AUTHORS)
                mod = service.split("-")[0]
                msg = rng.choice(COMMIT_MSGS[ctype]).format(m=mod)
                run_no += rng.randint(3, 17)
                ev = dict(
                    id=f"evt-{run_no}",
                    run_id=run_no,
                    timestamp=ts.isoformat(),
                    weekday=ts.strftime("%A"),
                    week=w + 1,
                    service=service,
                    env=env,
                    workflow="deploy" if env == "production" else "build-test-deploy-staging",
                    branch="main",
                    commit_sha=sha(rng),
                    commit_message=msg,
                    author=author,
                    change_type=ctype,
                    files_changed=files,
                    status="success",
                    stage=None,
                    error_signature=None,
                    error_log=None,
                    root_cause=None,
                    fix=None,
                    fixed_by=None,
                    time_to_fix_min=None,
                    duration_sec=rng.randint(240, 900),
                    source="history",
                )
                failure = None
                # P1: payments Friday prod config
                if service == "payments-service" and ctype == "config" and env == "production":
                    p = 0.75 if d == 4 else 0.12
                    if rng.random() < p:
                        c = P1_CAUSES[p1_idx % 3]
                        p1_idx += 1
                        failure = dict(stage="deploy", **{k: c[k] for k in ("sig", "log", "root", "fix")}, status="rolled_back" if rng.random() < 0.5 else "failure")
                if service == "payments-service" and ctype == "config" and d == 4:
                    ev["env"] = env = "production"
                    ev["workflow"] = "deploy"
                # P2: orders flaky test until week 31
                if not failure and service == "orders-service" and ctype in ("code", "migration", "deps"):
                    if rng.random() < (0.22 if w < 31 else 0.02):
                        failure = dict(stage="test", sig=P2["sig"], log=P2["log"], root=P2["root"],
                                       fix=P2["fix_rerun"] if w != 30 else P2["fix_final"], status="failure")
                # P3: inventory migration lock timeout in prod
                if not failure and service == "inventory-service" and ctype == "migration" and env == "production":
                    if rng.random() < 0.6:
                        failure = dict(stage="migrate", sig=P3["sig"], log=P3["log"], root=P3["root"], fix=P3["fix"], status="failure")
                # P4: search docker OOM on deps
                if not failure and service == "search-service" and ctype == "deps":
                    if rng.random() < (0.55 if w < 38 else 0.05):
                        failure = dict(stage="build", sig=P4["sig"], log=P4["log"], root=P4["root"], fix=P4["fix"], status="failure")
                # P5: auth pyjwt
                if not failure and service == "auth-service" and ctype == "deps":
                    if rng.random() < 0.35:
                        failure = dict(stage="test", sig=P5["sig"], log=P5["log"], root=P5["root"], fix=P5["fix"], status="failure")
                # P6: ledger jvm
                if not failure and service == "ledger-service" and ctype in ("config", "infra") and env == "production":
                    if rng.random() < 0.45:
                        failure = dict(stage="deploy", sig=P6["sig"], log=P6["log"], root=P6["root"], fix=P6["fix"], status="rolled_back")
                # P7: gateway
                if not failure and service == "api-gateway" and ctype == "config" and env == "production":
                    if rng.random() < 0.3:
                        failure = dict(stage="post-deploy", sig=P7["sig"], log=P7["log"], root=P7["root"], fix=P7["fix"], status="rolled_back")
                # background noise: generic transient failures
                if not failure and rng.random() < 0.025:
                    failure = dict(stage="build", sig="RUNNER_NETWORK_TRANSIENT",
                                   log="Error: getaddrinfo EAI_AGAIN ghcr.io\n##[error]Docker pull failed with exit code 1, back off 30s",
                                   root="Transient GitHub runner DNS failure pulling the base image.",
                                   fix="Re-ran the job; passed.", status="failure")
                if failure:
                    ev.update(status=failure["status"], stage=failure["stage"], error_signature=failure["sig"],
                              error_log=failure["log"].replace("2026-..", ts.strftime("%Y-%m-%d")).replace("2026/..", ts.strftime("%Y/%m/%d %H:%M:%S")),
                              root_cause=failure["root"], fix=failure["fix"], fixed_by=rng.choice(ONCALL),
                              time_to_fix_min=rng.choice([12, 18, 25, 34, 47, 62, 95, 140]))
                events.append(ev)
    events.sort(key=lambda e: e["timestamp"])
    return events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weeks", type=int, default=46)
    ap.add_argument("--seed", type=int, default=1218)
    a = ap.parse_args()
    evs = build(a.weeks, a.seed)
    OUT.write_text(json.dumps(evs, indent=1))
    fails = [e for e in evs if e["status"] != "success"]
    print(f"wrote {len(evs)} events ({len(fails)} failures/rollbacks) -> {OUT}")
    pf = [e for e in evs if e["service"] == "payments-service" and e["change_type"] == "config" and e["weekday"] == "Friday"]
    print(f"payments-service Friday config deploys: {len(pf)}, failed {sum(e['status'] != 'success' for e in pf)}")
    last6 = pf[-6:]
    print(f"  last 6: failed {sum(e['status'] != 'success' for e in last6)} of {len(last6)}")
    print("digest:", hashlib.md5(OUT.read_bytes()).hexdigest()[:8])


if __name__ == "__main__":
    main()
