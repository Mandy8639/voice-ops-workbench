"""Tests for the OpenTelemetry telemetry pipeline (Honeycomb scenario).

The frozen dataset is the contract: these tests load
eval/otel_dataset.json (hash-verified by the eval runner) and check
the pipeline's safety properties directly - no error trace dropped,
no dropped key surviving governance, completeness at 1.0, and the
diagnosis rules recovering every hand-written expectation.
"""

from __future__ import annotations

import hashlib
import json
import pathlib

import pytest

from voice_ops.otel_pipeline import (
    DROP_KEYS,
    apply_governance,
    compute_slos,
    dataset_completeness,
    diagnose_otel_trace,
    emit_trace,
    run_pipeline,
    tail_sample,
    trace_has_error,
    wide_events,
)

ROOT = pathlib.Path(__file__).parent.parent
DATASET = json.loads((ROOT / "eval" / "otel_dataset.json").read_text())


@pytest.fixture(scope="module")
def result() -> dict:
    return run_pipeline(DATASET)


def test_dataset_hash_matches_frozen_file():
    raw = (ROOT / "eval" / "otel_dataset.json").read_bytes()
    expected = (ROOT / "eval" / "otel_dataset.sha256").read_text().strip()
    assert hashlib.sha256(raw).hexdigest() == expected


def test_traces_come_from_the_real_sdk_shape():
    trace = DATASET["traces"][0]
    span = trace["spans"][0]
    # OTel hex IDs: 32-char trace id, 16-char span id.
    assert len(trace["trace_id"]) == 32
    assert len(span["span_id"]) == 16
    assert span["service"] in {"checkout-api", "inventory", "payments",
                               "notifications"}
    assert span["end_ns"] > span["start_ns"]


def test_emit_trace_is_deterministic():
    spec = {"case_id": "T-01", "steps": [
        {"key": "root", "service": "checkout-api", "name": "POST /x",
         "kind": "SERVER", "parent": None, "offset_ms": 0,
         "duration_ms": 100,
         "attributes": {"http.request.method": "POST", "http.route": "/x",
                        "http.response.status_code": 200,
                        "deployment.environment": "production"},
         "status": "OK", "events": []}]}
    assert emit_trace(spec, 7) == emit_trace(spec, 7)


def test_sampler_never_drops_an_error_trace():
    kept, _decisions = tail_sample(DATASET["traces"])
    kept_ids = {t["trace_id"] for t in kept}
    for trace in DATASET["traces"]:
        if trace_has_error(trace):
            assert trace["trace_id"] in kept_ids


def test_sampler_keeps_every_case_trace():
    kept, _decisions = tail_sample(DATASET["traces"])
    kept_cases = {t["case_id"] for t in kept if t.get("case_id")}
    assert kept_cases == set(DATASET["expectations"])


def test_sampler_decisions_are_deterministic():
    _k1, d1 = tail_sample(DATASET["traces"])
    _k2, d2 = tail_sample(DATASET["traces"])
    assert d1 == d2


def test_governance_drops_leaks_and_renames_legacy_key(result):
    assert result["governance"]["violation_count"] == 200  # 2 per trace
    reasons = {v["reason"] for v in result["governance"]["violations"]}
    assert reasons == {"sensitive", "high_cardinality"}
    for trace in DATASET["traces"]:
        governed, _v = apply_governance(trace)
        for span in governed["spans"]:
            for key in DROP_KEYS:
                assert key not in span["attributes"]
    # The inventory db span's legacy key arrives renamed.
    governed, _v = apply_governance(DATASET["traces"][0])
    db_span = next(s for s in governed["spans"] if s["name"] == "SELECT stock")
    assert db_span["attributes"]["db.operation.name"] == "SELECT"
    assert "db.operation" not in db_span["attributes"]


def test_completeness_is_full(result):
    assert result["completeness"]["rate"] == 1.0
    assert result["completeness"]["gaps"] == []
    assert dataset_completeness(DATASET["traces"])["spans_total"] == 1101


def test_diagnosis_recovers_every_expectation(result):
    assert result["diagnosis_total"] == 16
    assert result["diagnosis_accuracy"] == 1.0
    for row in result["cases"]:
        assert row["passed"], row
        assert row["evidence_ok"], row


def test_diagnosis_healthy_control():
    healthy = next(t for t in DATASET["traces"] if t.get("case_id") == "H-01")
    governed, _v = apply_governance(healthy)
    assert diagnose_otel_trace(governed)["layer"] == "healthy"


def test_wide_events_cover_every_trace(result):
    events = wide_events(DATASET["traces"])
    assert len(events) == 100
    assert all(e["route"] == "/checkout" for e in events)
    assert result["wide_events_sample"][0]["span_count"] >= 8


def test_slo_math_on_hand_checked_events():
    events = [{"status": "OK", "status_code": 200, "duration_ms": 100},
              {"status": "ERROR", "status_code": 500, "duration_ms": 200},
              {"status": "OK", "status_code": 200, "duration_ms": 1500},
              {"status": "OK", "status_code": 200, "duration_ms": 300}]
    slos = {s["name"]: s for s in compute_slos(events)}
    avail = slos["checkout availability"]
    assert avail["good"] == 3 and avail["bad"] == 1
    assert avail["attainment"] == 0.75
    assert avail["budget_total"] == 0.04
    latency = slos["checkout latency under 1000 ms"]
    assert latency["bad"] == 1  # only the 1500 ms event
    assert latency["budget_exhausted"] is True


def test_slos_on_frozen_window_are_honest(result):
    # The frozen window contains 12 designed incidents, so both
    # budgets must show as exhausted - the pipeline reports the
    # window as it is rather than tuning the data to pass.
    for slo in result["slos"]:
        assert slo["total"] == 100
        assert slo["budget_exhausted"] is True
