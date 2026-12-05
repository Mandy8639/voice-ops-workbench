"""Tests for the full A-C workflow store (dataset v2): trace
totals, blocked traces never invoking the agent, the correction
loop's structural cap, exactly-once releases, the findings loop's
regeneration discipline, and snapshot parity."""

import json
import pathlib

import pytest

from voice_ops.findings import aggregate_findings, render_findings
from voice_ops.reliability_workflow import seed_store

ROOT = pathlib.Path(__file__).parent.parent
DATASET = json.loads((ROOT / "eval" / "reliability_dataset.json")
                     .read_text())


@pytest.fixture(scope="module")
def seeded():
    return seed_store(DATASET)


def test_full_store_trace_and_outcome_totals(seeded):
    conn, _wf, records = seeded
    assert len(records) == 92
    outcomes = {}
    for r in records:
        key = (r["agent_config"], r["outcome"])
        outcomes[key] = outcomes.get(key, 0) + 1
    assert outcomes[("cg_v1", "released")] == 16
    assert outcomes[("cg_v2", "blocked")] == 7
    assert outcomes[("cg_v2", "held")] == 8
    assert outcomes[("cg_v2", "released")] == 45
    n = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
    assert n == 92


def test_blocked_traces_never_invoke_the_agent(seeded):
    _conn, _wf, records = seeded
    blocked = [r for r in records if r["outcome"] == "blocked"]
    assert len(blocked) == 7
    for r in blocked:
        assert not r["agent_invoked"]
        assert not any(s["span_type"] == "llm_call"
                       for s in r["trace"]["spans"])


def test_correction_cap_and_exactly_once(seeded):
    _conn, wf, records = seeded
    for r in records:
        assert all(a["attempt_no"] <= 2
                   for a in r["correction_attempts"])
        if r["outcome"] == "released":
            assert r["final_post_allow"] and r["release_count"] == 1
    assert wf.ledger.violations == 0
    c12 = [r for r in records if r["case_id"] == "C12"][0]
    assert len(c12["correction_attempts"]) == 2
    assert c12["outcome"] == "held"


def test_bc_traces_are_not_eval_scored(seeded):
    conn, _wf, _records = seeded
    n_eval = conn.execute(
        "SELECT COUNT(*) FROM eval_results").fetchone()[0]
    assert n_eval == 272  # group A only, per the v2 scoring decision
    n_guardrail = conn.execute(
        "SELECT COUNT(*) FROM guardrail_events").fetchone()[0]
    assert n_guardrail == 93 + 111  # pre + post events, A-C store


def test_findings_regeneration_is_byte_identical(seeded):
    conn, _wf, _records = seeded
    doc1 = render_findings(conn)
    doc2 = render_findings(conn)
    assert doc1 == doc2
    committed = (ROOT / "FIELD_FINDINGS.md").read_text()
    assert committed == doc1
    findings = aggregate_findings(conn)
    assert findings[0]["failure_mode"] == "superseded_version"
    assert findings[0]["occurrence_count"] == 12


def test_snapshot_parity_with_d_queries(seeded):
    from voice_ops.api import build_snapshot
    conn, _wf, _records = seeded
    from voice_ops.trace_store import run_query_file
    expected = json.loads(
        (ROOT / "eval" / "reliability_expected_d.json").read_text())
    snap = build_snapshot()["reliability"]
    for case in DATASET["cases"]:
        if case["group"] == "D":
            assert snap["d_queries"][case["id"]] == expected[case["id"]]
            live = [list(r) for r in run_query_file(
                conn, (ROOT / case["query_file"]).read_text())]
            assert snap["d_queries"][case["id"]] == live
