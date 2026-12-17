"""End-to-end test of the demo story on the offline backend (no API keys, no network)."""
import os
import sys
import tempfile
from pathlib import Path

os.environ["MEMORY_BACKEND"] = "local"
os.environ["GROQ_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import config  # noqa: E402

_tmp = Path(tempfile.mkdtemp())
config.LIVE_EVENTS_FILE = _tmp / "live.json"
config.LOCAL_MEMORY_FILE = _tmp / "mem.json"
config.GROQ_API_KEY = ""

from fastapi.testclient import TestClient  # noqa: E402

from backend.main import app  # noqa: E402
from backend.signatures import fingerprint  # noqa: E402


def test_fingerprints_match_history():
    import json
    for e in json.loads(config.HISTORY_FILE.read_text()):
        if e["error_log"]:
            assert fingerprint(e["error_log"]) == e["error_signature"]


def test_demo_story_learning_curve():
    with TestClient(app) as c:
        st = c.get("/api/status").json()
        assert st["memory_backend"] == "local" and st["memory_stats"]["memories"] > 400

        # Pre-deploy risk is computed from remembered outcomes
        r = c.post("/api/risk", json={"service": "payments-service", "change_type": "config",
                                      "env": "production", "weekday": "Friday"}).json()
        assert r["level"] == "high" and "failed 4 of the last 6" in r["headline"]
        assert {x["signature"] for x in r["causes"]} >= {"SECRET_NOT_SYNCED", "CONFIG_SCHEMA_VALIDATION"}

        # Run 1: new pattern -> generic
        r1 = c.post("/api/simulate/run1_missing_env_checkout").json()
        assert r1["diagnosis"]["seen_before"] is False
        id1 = r1["event"]["id"]
        c.post(f"/api/events/{id1}/resolve", json={"root_cause": "env var missing in staging configmap",
                                                     "fix": "Add FEATURE_FLAGS_URL to deploy/k8s/staging/configmap.yaml"})

        # Run 2: similar failure elsewhere -> recalled with the fix
        r2 = c.post("/api/simulate/run2_missing_env_notification").json()["diagnosis"]
        assert r2["seen_before"] is True and "configmap" in " ".join(r2["fix_steps"]).lower()
        assert r2["confidence"] > r1["diagnosis"]["confidence"]

        # Feedback is retained and raises confidence next time
        id2 = c.get("/api/timeline?limit=1").json()[0]["id"]
        assert c.post(f"/api/events/{id2}/feedback", json={"verdict": "confirmed"}).status_code == 200
        r3 = c.post("/api/simulate/run3_missing_env_checkout_prod").json()["diagnosis"]
        assert r3["confidence"] > r2["confidence"]

        # memory off vs on
        id3 = r3["event_id"]
        cmp = c.post(f"/api/events/{id3}/compare").json()
        assert cmp["memory_off"]["seen_before"] is False and cmp["memory_on"]["seen_before"] is True

        ins = c.get("/api/insights").json()
        assert [i["confidence"] for i in ins["interactions"]] == sorted(i["confidence"] for i in ins["interactions"])

        # chat fallback routes to the risk tool
        ans = c.post("/api/chat", json={"message": "Is it risky to deploy a payments config change on Friday?"}).json()
        assert "4 of the last 6" in ans["answer"]

        # CI ingest endpoint
        ing = c.post("/api/ingest", json={"service": "search-service", "files_changed": ["package-lock.json"],
                                          "error_log": "ERROR: process \"/bin/sh -c npm run build\" did not complete successfully: exit code: 137"}).json()
        assert ing["diagnosis"]["seen_before"] is True and "markdown" in ing

        assert c.post("/api/demo/reset").json()["removed"] >= 4
