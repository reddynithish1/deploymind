"""Scripted live failures for the demo story (Run 1 -> Run 2 -> Run 3) plus replays of historical patterns."""
from __future__ import annotations

SCENARIOS: dict[str, dict] = {
    "run1_missing_env_checkout": dict(
        title="Run 1 - checkout-service: build breaks in staging",
        service="checkout-service", env="staging", workflow="build-test-deploy-staging", stage="deploy",
        change_type="code", author="meera.joshi", commit_message="Add remote feature-flag client to pricing",
        files_changed=["src/checkout/pricing.py", "src/checkout/settings.py"],
        error_log="""Run kubectl rollout status deployment/checkout-service -n staging --timeout=180s
Waiting for deployment "checkout-service" rollout to finish: 0 of 3 updated replicas are available...
--- logs: checkout-service-5f7d6c9b84-kq2zp ---
Traceback (most recent call last):
  File "/app/src/checkout/main.py", line 14, in <module>
    settings = Settings()
  File "/usr/local/lib/python3.11/site-packages/pydantic_settings/main.py", line 84, in __init__
    super().__init__(**__pydantic_self__._settings_build_values(values))
pydantic_core._pydantic_core.ValidationError: 1 validation error for Settings
FEATURE_FLAGS_URL
  Field required [type=missing, input_value={...}, input_type=dict]
error: deployment "checkout-service" exceeded its progress deadline
##[error]Process completed with exit code 1.""",
        resolution=dict(
            root_cause="PR added a new required setting FEATURE_FLAGS_URL to checkout Settings, but it was never added to the staging ConfigMap or the GitHub 'staging' environment variables, so pods crashed at boot.",
            fix="Added FEATURE_FLAGS_URL to deploy/k8s/staging/configmap.yaml and to GitHub Environment 'staging' variables, then re-ran the deploy. Follow-up: CI step `scripts/check_env_parity.py` compares Settings fields with the ConfigMap keys for every environment.",
        ),
    ),
    "run2_missing_env_notification": dict(
        title="Run 2 - notification-service: similar failure, different service",
        service="notification-service", env="staging", workflow="build-test-deploy-staging", stage="deploy",
        change_type="code", author="dev.patel", commit_message="Switch transactional email to SendGrid",
        files_changed=["src/notify/email.py", "src/notify/settings.py"],
        error_log="""--- logs: notification-service-84c9f7d5b-7m4lx ---
Traceback (most recent call last):
  File "/app/src/notify/main.py", line 11, in <module>
    settings = Settings()
pydantic_core._pydantic_core.ValidationError: 1 validation error for Settings
SENDGRID_API_KEY
  Field required [type=missing, input_value={...}, input_type=dict]
Back-off restarting failed container notification in pod notification-service-84c9f7d5b-7m4lx
##[error]Process completed with exit code 1.""",
        resolution=dict(
            root_cause="New required setting SENDGRID_API_KEY was added in code but not provisioned in the staging Secret.",
            fix="Created the key in Vault secret/notification/staging, added it to deploy/k8s/staging/externalsecret.yaml, re-ran deploy; added the service to the env-parity CI check.",
        ),
    ),
    "run3_missing_env_checkout_prod": dict(
        title="Run 3 - checkout-service: same mistake reaches production",
        service="checkout-service", env="production", workflow="deploy", stage="deploy",
        change_type="code", author="rahul.verma", commit_message="Enable remote feature flags in prod",
        files_changed=["src/checkout/pricing.py", "helm/checkout-service/values-prod.yaml"],
        error_log="""--- logs: checkout-service-6c8b9f7d4-zt9wq (production) ---
pydantic_core._pydantic_core.ValidationError: 1 validation error for Settings
FEATURE_FLAGS_URL
  Field required [type=missing, input_value={...}, input_type=dict]
Readiness probe failed: HTTP probe failed with statuscode: 503
Error: UPGRADE FAILED: release checkout-service failed, and has been rolled back due to atomic being set
##[error]Process completed with exit code 1.""",
        resolution=dict(
            root_cause="FEATURE_FLAGS_URL was added to staging only; the production ConfigMap (deploy/k8s/prod/configmap.yaml) was never updated.",
            fix="Added FEATURE_FLAGS_URL to deploy/k8s/prod/configmap.yaml, re-ran deploy; extended check_env_parity.py to run against prod before the deploy job.",
        ),
    ),
    "replay_flaky_orders": dict(
        title="Replay - orders-service flaky test",
        service="orders-service", env="staging", workflow="build-test-deploy-staging", stage="test",
        change_type="code", author="sneha.reddy", commit_message="Add order notes field",
        files_changed=["src/orders/api/v2.py"],
        error_log="""tests/integration/test_checkout_flow.py::test_concurrent_reservation FAILED                [ 63%]
>       assert db.count_reservations(sku="SKU-88213") == 1
E       AssertionError: assert 2 == 1
WARNING  orders.reservation:reservation.py:77 could not serialize access due to concurrent update
FAILED tests/integration/test_checkout_flow.py::test_concurrent_reservation - AssertionError: assert 2 == 1
==================== 1 failed, 412 passed, 3 skipped in 181.02s ===================""",
        resolution=None,
    ),
    "replay_search_oom": dict(
        title="Replay - search-service Docker build OOM",
        service="search-service", env="staging", workflow="build-test-deploy-staging", stage="build",
        change_type="deps", author="li.wei", commit_message="Renovate: update search lockfile",
        files_changed=["package.json", "package-lock.json"],
        error_log="""#14 41.83 FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory
#14 ERROR: process "/bin/sh -c npm run build" did not complete successfully: exit code: 137
ERROR: failed to solve: process "/bin/sh -c npm run build" did not complete successfully: exit code: 137""",
        resolution=None,
    ),
    "replay_payments_friday": dict(
        title="Replay - payments-service Friday config deploy",
        service="payments-service", env="production", workflow="deploy", stage="deploy",
        change_type="config", author="priya.sharma", commit_message="Rotate Stripe webhook settings",
        files_changed=["config/payments/providers.yaml", "deploy/k8s/prod/externalsecret.yaml"],
        error_log="""KeyError: 'STRIPE_WEBHOOK_SECRET'
ExternalSecret payments-prod-secrets: SecretSyncedError: could not get secret data from provider: key "secret/payments/prod" property "STRIPE_WEBHOOK_SECRET_V2" not found
Readiness probe failed: HTTP probe failed with statuscode: 503""",
        resolution=None,
    ),
}
