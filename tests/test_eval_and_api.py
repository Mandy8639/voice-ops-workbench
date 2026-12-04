"""Eval-integrity tests: the frozen dataset hash must verify, and the
API must serve the computed snapshot."""

import hashlib
import pathlib

ROOT = pathlib.Path(__file__).parent.parent


def test_dataset_hash_matches_frozen():
    raw = (ROOT / "eval" / "dataset.json").read_bytes()
    frozen = (ROOT / "eval" / "dataset.sha256").read_text().strip()
    assert hashlib.sha256(raw).hexdigest() == frozen


def test_dataset_has_48_cases_in_spec_mix():
    import json
    dataset = json.loads((ROOT / "eval" / "dataset.json").read_text())
    from collections import Counter
    counts = Counter(c["type"] for c in dataset["cases"])
    assert counts == {"diagnosis": 16, "booking": 10, "reconciliation": 6,
                      "replay": 12, "safety": 4}
    assert dataset["case_count"] == 48


def test_api_summary_serves_results():
    from fastapi.testclient import TestClient
    from voice_ops.api import app
    client = TestClient(app)
    resp = client.get("/api/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert body["results"]["metrics"]["diagnosis_accuracy"] == 1.0
    assert body["replay"]["patched_passed"] == 12


def test_api_webhook_endpoint():
    from fastapi.testclient import TestClient
    from voice_ops.api import app
    client = TestClient(app)
    resp = client.post("/api/webhooks/call.completed",
                       json={"call_id": "X-9", "outcome": "missed"})
    assert resp.status_code == 200
    assert resp.json()["triggered"]["task"] == "follow_up_call"
