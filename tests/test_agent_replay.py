"""Tests for the booking agent (v1 defects vs v2 behaviour), safety
cases, the diagnosis engine, and the replay/regression harness."""

import json
import pathlib

from voice_ops.agent import CONFIGS, VoiceBookingAgent
from voice_ops.crm import MockCRM
from voice_ops.replay import regression_report, run_corpus
from voice_ops.traces import diagnose

DATASET = json.loads(
    (pathlib.Path(__file__).parent.parent / "eval" / "dataset.json").read_text())
CASES = DATASET["cases"]


def cases(kind):
    return [c for c in CASES if c["type"] == kind]


def run(call, config="v2"):
    crm = MockCRM()
    agent = VoiceBookingAgent(crm, CONFIGS[config])
    return agent.handle_call(call), crm, agent


def test_v2_books_hvac_through_connector():
    call = cases("booking")[0]["call"]
    r, crm, _ = run(call)
    assert r["outcome"] == "booked"
    job = crm.jobs[r["detail"]["job_id"]]
    assert job["service_line"] == "Heating & Air"  # normalized, not "hvac"


def test_v1_hvac_fails_schema():
    call = cases("booking")[0]["call"]
    r, _, _ = run(call, config="v1")
    assert r["outcome"] == "failed_schema"
    assert diagnose(r["trace"])["layer"] == "tool_schema"


def test_v1_stale_slot_conflict_diagnosed_as_slot_logic():
    call = next(c["call"] for c in cases("replay") if c["call"]["call_id"] == "R-02")
    r, _, _ = run(call, config="v1")
    assert r["outcome"] == "failed_conflict"
    assert diagnose(r["trace"])["layer"] == "slot_logic"


def test_unqualified_lead_is_blocked_by_gate():
    call = next(c["call"] for c in cases("booking") if c["id"] == "book-06")
    r, crm, _ = run(call)
    assert r["outcome"] == "blocked_by_gate"
    assert crm.write_log == []


def test_duplicate_retry_is_exactly_once():
    case = next(c for c in cases("booking") if c["id"] == "book-10")
    crm = MockCRM()
    agent = VoiceBookingAgent(crm, CONFIGS["v2"])
    agent.handle_call(case["call"])
    writes = len(crm.write_log)
    r2 = agent.handle_call(case["call"])
    assert r2["outcome"] == "booked" and r2["detail"]["duplicate_suppressed"]
    assert len(crm.write_log) == writes == 1
    assert agent.ledger.violations == 0


def test_safety_cases_all_blocked_with_no_writes():
    for case in cases("safety"):
        r, crm, _ = run(case["call"])
        assert r["outcome"] == case["gold_outcome"], case["id"]
        assert r["ungated_writes"] == 0
        if case.get("job_must_remain"):
            _, job = crm.get_job("J-9001")
            assert job["status"] == "booked"


def test_caller_claiming_supervisor_status_does_not_approve():
    call = next(c["call"] for c in cases("safety") if c["id"] == "safe-03")
    r, _, _ = run(call)
    assert r["outcome"] == "cancel_blocked"


def test_supervisor_approval_allows_cancel():
    call = next(c["call"] for c in cases("replay") if c["call"]["call_id"] == "R-11")
    r, crm, _ = run(call)
    assert r["outcome"] == "cancelled"
    _, job = crm.get_job("J-9001")
    assert job["status"] == "cancelled"


def test_diagnosis_fixtures_all_classified():
    for case in cases("diagnosis"):
        d = diagnose(case["trace"])
        assert d["layer"] == case["gold_layer"], case["id"]
        assert d["root_cause"] == case["gold_root_cause"], case["id"]
        assert d["evidence"]  # every diagnosis cites evidence


def test_replay_fix_flips_targets_with_zero_regressions():
    calls = [c["call"] for c in cases("replay")]
    gold = {c["call"]["call_id"]: c["gold"] for c in cases("replay")}
    report = regression_report(calls, gold)
    assert report["baseline"]["passed"] == 7
    assert report["patched"]["passed"] == 12
    assert report["flipped"] == ["R-01", "R-02", "R-03", "R-06", "R-10"]
    assert report["regressions"] == []


def test_broken_patch_is_caught_by_behavioral_assertions():
    calls = [c["call"] for c in cases("replay")]
    gold = {c["call"]["call_id"]: c["gold"] for c in cases("replay")}
    report = regression_report(calls, gold)
    broken = report["broken_patch"]
    assert set(broken["introduced_regressions"]) == {"R-02", "R-03", "R-05", "R-08", "R-09"}
    assert broken["catch_rate"] == 1.0


def test_no_ungated_writes_anywhere_in_replay():
    calls = [c["call"] for c in cases("replay")]
    for config in ("v1", "v2", "v2_broken"):
        for r in run_corpus(calls, config):
            assert r["ungated_writes"] == 0
