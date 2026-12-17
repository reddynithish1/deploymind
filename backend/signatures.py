"""Fingerprint raw CI logs into stable error signatures + generic (memory-less) advice."""
from __future__ import annotations

import re

RULES: list[tuple[str, re.Pattern, str]] = [
    ("FLAKY_TEST_CONCURRENT_RESERVATION", re.compile(r"test_concurrent_reservation"), "Intermittent integration test failure."),
    ("CONFIG_SCHEMA_VALIDATION", re.compile(r"validation error for Settings[\s\S]*(int_parsing|valid integer)"), "Config value failed schema validation."),
    ("SECRET_NOT_SYNCED", re.compile(r"SecretSyncedError|ExternalSecret.*not found"), "Secret not synced to target environment."),
    ("HELM_VALUES_INDENTATION", re.compile(r"unknown field \"envFrom\""), "Invalid Kubernetes manifest from Helm values."),
    ("MISSING_ENV_VAR", re.compile(r"KeyError: '[A-Z][A-Z0-9_]+'|\n[A-Z][A-Z0-9_]{3,}\n\s+Field required|environment variable [A-Z_]+ .*(not set|missing)", re.I),
     "A required environment variable / setting is missing in the target environment."),
    ("MIGRATION_LOCK_TIMEOUT", re.compile(r"LockNotAvailable|lock timeout", re.I), "Database migration lock timeout."),
    ("DOCKER_BUILD_OOM_137", re.compile(r"heap out of memory|exit code: 137"), "Build ran out of memory."),
    ("PYJWT_IMPORT_ERROR", re.compile(r"cannot import name .* from 'jwt'"), "Dependency upgrade broke an import."),
    ("JVM_OOMKILLED_READINESS", re.compile(r"OOMKilled"), "Container OOM-killed."),
    ("GATEWAY_502_UPSTREAM_TIMEOUT", re.compile(r"upstream timed out|502 rate"), "Gateway upstream timeouts after deploy."),
    ("RUNNER_NETWORK_TRANSIENT", re.compile(r"EAI_AGAIN|getaddrinfo"), "Transient runner network failure."),
]

GENERIC_ADVICE = {
    "MISSING_ENV_VAR": ["Check which variable is missing in the error output.",
                        "Verify it is defined for this environment (CI secrets, ConfigMap/Secret, .env).",
                        "Re-run the pipeline after adding it."],
    "DOCKER_BUILD_OOM_137": ["Exit code 137 usually means out-of-memory.", "Increase build memory or the runner size.", "Reduce build parallelism."],
    "MIGRATION_LOCK_TIMEOUT": ["Check for long-running transactions holding locks.", "Retry during low traffic.", "Consider smaller migrations."],
    "FLAKY_TEST_CONCURRENT_RESERVATION": ["Re-run the failed job to check for flakiness.", "Look for shared state between tests."],
}
DEFAULT_ADVICE = ["Read the first error in the log, not the last.", "Compare the failing commit's diff with the last green build.",
                  "Re-run once to rule out flakiness, then roll back if production is affected."]


def fingerprint(log: str) -> str:
    log = log or ""
    for sig, rx, _ in RULES:
        if rx.search(log):
            return sig
    m = re.search(r"([A-Za-z]+(Error|Exception))", log)
    return f"UNCLASSIFIED_{m.group(1).upper()}" if m else "UNCLASSIFIED"


def missing_var(log: str) -> str | None:
    m = re.search(r"KeyError: '([A-Z][A-Z0-9_]+)'", log or "") or re.search(r"\n([A-Z][A-Z0-9_]{3,})\n\s+Field required", log or "")
    return m.group(1) if m else None


def generic_advice(sig: str) -> list[str]:
    return GENERIC_ADVICE.get(sig, DEFAULT_ADVICE)
