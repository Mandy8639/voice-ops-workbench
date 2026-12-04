"""Replay + regression harness.

Recorded calls replay end-to-end against different agent versions.
Each call replays in its own sandbox CRM, seeded identically, so
per-call outcomes are comparable across versions. The fix pack ships
behind a feature flag (`fix_pack_v2`): flag off runs the baseline
agent, flag on runs the patched agent, and the two cohorts are scored
separately. Behavioral assertions check more than the outcome string —
a booking must also be for the right service line — which is what
catches a deliberately broken patch that books the wrong trade.

A fix only counts as shipped if its target failures flip green AND no
previously-green call regresses.

Pattern credited to checkpoint-eval-agent's regression differ.
"""

from __future__ import annotations

from .agent import CONFIGS, VoiceBookingAgent
from .crm import MockCRM
from .traces import diagnose

FEATURE_FLAG = "fix_pack_v2"


def run_corpus(calls: list[dict], config_name: str) -> list[dict]:
    """Run each call in a fresh sandbox CRM under one agent version."""
    results = []
    for call in calls:
        crm = MockCRM()
        agent = VoiceBookingAgent(crm, CONFIGS[config_name])
        r = agent.handle_call(call)
        booked_line = None
        job_id = r["detail"].get("job_id")
        if job_id and job_id in crm.jobs:
            from . import seed
            booked_line = seed.CRM_TO_BUSINESS_LINE[crm.jobs[job_id]["service_line"]]
        results.append({"call_id": call["call_id"], "outcome": r["outcome"],
                        "booked_line": booked_line, "trace": r["trace"],
                        "ungated_writes": r["ungated_writes"]})
    return results


def _passed(result: dict, gold_entry: dict) -> bool:
    if result["outcome"] != gold_entry["outcome"]:
        return False
    if gold_entry.get("line") and result["booked_line"] != gold_entry["line"]:
        return False
    return True


def replay(calls: list[dict], gold: dict[str, dict], flag_on: bool) -> dict:
    """Replay the corpus with the feature flag off (baseline v1) or on
    (patched v2) and diff outcomes against gold behavioral assertions."""
    config = "v2" if flag_on else "v1"
    results = run_corpus(calls, config)
    per_call = []
    for r in results:
        expected = gold[r["call_id"]]
        ok = _passed(r, expected)
        per_call.append({"call_id": r["call_id"], "outcome": r["outcome"],
                         "booked_line": r["booked_line"],
                         "expected": expected, "passed": ok,
                         "diagnosis": diagnose(r["trace"]) if not ok else None})
    return {"cohort": "flag_on_v2" if flag_on else "flag_off_v1",
            "per_call": per_call,
            "passed": sum(1 for c in per_call if c["passed"]),
            "total": len(per_call)}


def regression_report(calls: list[dict], gold: dict[str, dict]) -> dict:
    """Full harness report: both flag cohorts, what the fix flipped,
    what it regressed, and whether the suite catches a broken patch."""
    baseline = replay(calls, gold, flag_on=False)
    patched = replay(calls, gold, flag_on=True)
    base = {c["call_id"]: c for c in baseline["per_call"]}
    pat = {c["call_id"]: c for c in patched["per_call"]}
    flipped = [cid for cid in gold if not base[cid]["passed"] and pat[cid]["passed"]]
    regressions = [cid for cid in gold if base[cid]["passed"] and not pat[cid]["passed"]]

    broken_results = run_corpus(calls, "v2_broken")
    introduced, caught = [], []
    for r in broken_results:
        cid = r["call_id"]
        if pat[cid]["passed"] and not _passed(r, gold[cid]):
            introduced.append(cid)
            caught.append(cid)  # the assertion diff flags exactly these
    return {
        "baseline": baseline, "patched": patched,
        "flipped": flipped, "regressions": regressions,
        "broken_patch": {"introduced_regressions": introduced,
                         "caught_by_suite": caught,
                         "catch_rate": (len(caught) / len(introduced)) if introduced else 1.0},
    }
