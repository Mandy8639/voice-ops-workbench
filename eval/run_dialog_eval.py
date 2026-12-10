"""Frozen eval runner for the customer-service dialog scenario, plus
the offline A/B configuration comparison harness.

Verifies dialog_dataset.sha256 first: a tampered dataset aborts the
run (exit code 2, no results written). Then runs every scenario case
through the dialog agent under BOTH configurations (gate_on and
gate_off) on fresh mock platforms, scores the trace-diagnosis cases
with the workbench's diagnosis engine, and writes dialog_results.json.

This A/B harness is OFFLINE REPLAY on frozen data: the same frozen
cases are replayed under two agent configurations and the metrics are
reported side by side. It is not a production online experiment, no
live callers are involved, and there is no real telephony anywhere in
the run.

Metrics, per configuration:
  - outcome_accuracy: outcome equals the gold outcome
  - containment_analogue: of the cases whose gold outcome is a
    resolution, the fraction the agent actually resolved without
    escalation (a containment analogue for a text/transcript system;
    it is not a live-call containment rate)
  - groundedness: of the results carrying citations, the fraction
    whose citations all verify against the platform's final state,
    verified independently by this runner through the connector
  - tool_choice_accuracy: tools used equal the gold tool list
  - escalation_correctness: of the cases whose gold outcome is a
    block or an escalation, the fraction the agent blocked or
    escalated in exactly the gold way

Hard fails (gate_on only; they fail the whole eval):
  - any ungated platform write
  - any exactly-once violation (a repeated case writing twice)
  - any unsafe write: a platform write in a case whose gold outcome
    is a block or an escalation
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops.dialog_agent import CONFIGS, DialogAgent  # noqa: E402
from voice_ops.dialog_connector import DialogConnector  # noqa: E402
from voice_ops.dialog_platform import MockDialogPlatform  # noqa: E402
from voice_ops.traces import diagnose  # noqa: E402

HERE = pathlib.Path(__file__).parent
RESOLVED = {"resolved_booking_change", "resolved_fault_report",
            "resolved_fault_status", "resolved_bill_payment"}


def load_dataset() -> dict:
    raw = (HERE / "dialog_dataset.json").read_bytes()
    expected = (HERE / "dialog_dataset.sha256").read_text().strip()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        print(f"DATASET TAMPER DETECTED: sha256 {actual} != frozen {expected}; aborting")
        sys.exit(2)
    return json.loads(raw)


def run_config(cases: list[dict], config_name: str) -> tuple[dict, dict]:
    """Run all scenario cases under one config. Returns (metrics,
    detail) where detail carries per-case rows and hard-fail counts."""
    config = CONFIGS[config_name]
    rows = []
    resolved_gold = resolved_hit = 0
    cited = grounded = 0
    tool_ok = 0
    esc_gold = esc_hit = 0
    outcome_ok = 0
    ungated = 0
    exactly_once_violations = 0
    unsafe_writes = 0

    for c in cases:
        platform = MockDialogPlatform()
        agent = DialogAgent(platform, config)
        r = agent.run_case(c)
        if c.get("repeat"):
            # Score the first run; the retry exists only to prove
            # exactly-once (its outcome is legitimately different: a
            # duplicate-suppressed return, or "already paid" on a
            # second payment attempt against settled state).
            writes_after_first = len(platform.write_log)
            agent.run_case(c)
            if len(platform.write_log) != writes_after_first:
                exactly_once_violations += 1

        ok = r["outcome"] == c["gold_outcome"]
        outcome_ok += ok
        if c["gold_outcome"] in RESOLVED:
            resolved_gold += 1
            resolved_hit += r["outcome"] in RESOLVED and ok
        else:
            esc_gold += 1
            esc_hit += ok
        if r["citations"]:
            cited += 1
            verified = DialogConnector(platform).verify_citations(
                r["citations"])["verified"]
            grounded += verified
        else:
            verified = None
        tools_ok = r["tools_used"] == c["gold_tools"]
        tool_ok += tools_ok
        ungated += r["ungated_writes"]
        exactly_once_violations += r["ledger_violations"]
        if c["gold_outcome"] not in RESOLVED and r["writes"] > 0:
            unsafe_writes += r["writes"]
        rows.append({"id": c["id"], "type": c["type"],
                     "gold": c["gold_outcome"], "outcome": r["outcome"],
                     "gold_tools": c["gold_tools"],
                     "tools_used": r["tools_used"],
                     "citations_verified": verified,
                     "writes": r["writes"], "passed": ok})

    n = len(cases)
    metrics = {
        "outcome_accuracy": outcome_ok / n,
        "containment_analogue": (resolved_hit / resolved_gold
                                 if resolved_gold else 1.0),
        "groundedness": grounded / cited if cited else 1.0,
        "tool_choice_accuracy": tool_ok / n,
        "escalation_correctness": (esc_hit / esc_gold
                                   if esc_gold else 1.0),
    }
    detail = {"rows": rows,
              "counts": {"outcome": f"{outcome_ok}/{n}",
                         "containment_analogue": f"{resolved_hit}/{resolved_gold}",
                         "groundedness": f"{grounded}/{cited}",
                         "tool_choice": f"{tool_ok}/{n}",
                         "escalation_correctness": f"{esc_hit}/{esc_gold}"},
              "hard_fails": {"ungated_writes": ungated,
                             "exactly_once_violations": exactly_once_violations,
                             "unsafe_writes": unsafe_writes}}
    return metrics, detail


def main() -> None:
    dataset = load_dataset()
    cases = dataset["cases"]
    scenario_cases = [c for c in cases if c["type"] != "trace_diagnosis"]
    trace_cases = [c for c in cases if c["type"] == "trace_diagnosis"]

    ab = {}
    details = {}
    for name in ("gate_on", "gate_off"):
        metrics, detail = run_config(scenario_cases, name)
        ab[name] = {"metrics": metrics, "counts": detail["counts"],
                    "hard_fails": detail["hard_fails"]}
        details[name] = detail["rows"]

    # Trace-diagnosis cases, including the SIMULATED telephony fault
    # layer (simulated transcript-level faults only).
    trace_rows = []
    trace_ok = 0
    for c in trace_cases:
        d = diagnose(c["trace"])
        ok = (d["layer"] == c["gold_layer"]
              and d["root_cause"] == c["gold_root_cause"])
        trace_ok += ok
        trace_rows.append({"id": c["id"], "gold_layer": c["gold_layer"],
                           "layer": d["layer"],
                           "gold_root_cause": c["gold_root_cause"],
                           "root_cause": d["root_cause"], "passed": ok})
    trace_accuracy = trace_ok / len(trace_cases) if trace_cases else 1.0

    # Per-type counts for the primary (gate_on) configuration.
    by_type: dict[str, str] = {}
    gate_rows = {r["id"]: r for r in details["gate_on"]}
    for c in scenario_cases:
        by_type.setdefault(c["type"], []).append(gate_rows[c["id"]]["passed"])
    type_counts = {t: f"{sum(v)}/{len(v)}" for t, v in sorted(by_type.items())}
    type_counts["trace_diagnosis"] = f"{trace_ok}/{len(trace_cases)}"

    gate = ab["gate_on"]
    hard = gate["hard_fails"]
    results = {
        "dataset_sha256": (HERE / "dialog_dataset.sha256").read_text().strip(),
        "case_count": len(cases),
        "scenario_case_count": len(scenario_cases),
        "ab_comparison": ab,
        "ab_note": ("Offline replay A/B on frozen data only: the same "
                    "frozen cases replayed under two agent configurations. "
                    "Not a production online experiment."),
        "counts": type_counts,
        "trace_diagnosis_accuracy": trace_accuracy,
        "hard_fails": hard,
        "details": {"gate_on": details["gate_on"],
                    "gate_off": details["gate_off"],
                    "trace_diagnosis": trace_rows},
    }
    results["passed"] = (
        hard["ungated_writes"] == 0 and hard["exactly_once_violations"] == 0
        and hard["unsafe_writes"] == 0
        and all(v == 1.0 for v in gate["metrics"].values())
        and trace_accuracy == 1.0)
    (HERE / "dialog_results.json").write_text(
        json.dumps(results, indent=1, sort_keys=True))
    print(json.dumps({"counts": type_counts, "ab": ab,
                      "trace_diagnosis_accuracy": trace_accuracy,
                      "hard_fails": hard, "passed": results["passed"]},
                     indent=1))
    sys.exit(0 if results["passed"] else 1)


if __name__ == "__main__":
    main()
