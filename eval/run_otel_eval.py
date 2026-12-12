"""Frozen eval runner for the OpenTelemetry incident-replay scenario.

Verifies otel_dataset.sha256 first: a tampered dataset aborts the
run (exit code 2, no results written). Then runs the collector-style
pipeline (governance -> tail sampling -> wide events -> SLOs ->
diagnosis) over the frozen 100-trace window and writes
otel_results.json.

Metrics:
  - diagnosis_accuracy: of the 16 hand-designed cases, the fraction
    whose defect layer the diagnosis rules recover from span data
    alone (expectations are hand-written in the generator,
    independently of the rules)
  - evidence_accuracy: of those cases, the fraction where the cited
    evidence span is the hand-written expected span
  - telemetry_completeness: fraction of spans carrying every
    attribute their contract requires (after governance renames)
  - sampling_integrity: fraction of raw error traces the tail
    sampler retained (contract: all of them)

Hard fails (any one fails the whole eval):
  - sampling_integrity below 1.0 (an error trace was dropped)
  - telemetry_completeness below 1.0
  - any of the 16 cases missing from the kept set
  - diagnosis_accuracy below 1.0 on the frozen set (deterministic
    rules against hand-written expectations: a miss means the rules
    or the case design are wrong, and the gate exists to catch it)
  - any governed span still carrying a dropped key (a credential or
    a high-cardinality id reaching the event stream)

Honest scope: all traffic is synthetic and generated through the
OTel SDK locally; the collector is an in-process implementation of
a collector-shaped config, not an otelcol binary; tail sampling is
Refinery's core idea at pipeline level, not Refinery; no Honeycomb
account or API is involved.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops.otel_pipeline import DROP_KEYS, run_pipeline  # noqa: E402

HERE = pathlib.Path(__file__).parent


def load_dataset() -> dict:
    raw = (HERE / "otel_dataset.json").read_bytes()
    expected = (HERE / "otel_dataset.sha256").read_text().strip()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        print(f"DATASET TAMPER DETECTED: sha256 {actual} != frozen {expected}; aborting")
        sys.exit(2)
    return json.loads(raw)


def main() -> int:
    dataset = load_dataset()
    result = run_pipeline(dataset)

    # Leak check: no governed span may still hold a dropped key.
    from voice_ops.otel_pipeline import apply_governance
    leak_count = 0
    for trace in dataset["traces"]:
        governed_trace, _ = apply_governance(trace)
        for span in governed_trace["spans"]:
            leak_count += sum(1 for key in DROP_KEYS
                              if key in span["attributes"])

    hard_fails = []
    if result["sampling"]["sampling_integrity"] < 1.0:
        hard_fails.append("error trace dropped by the tail sampler")
    if result["completeness"]["rate"] < 1.0:
        hard_fails.append("telemetry completeness below 1.0")
    if result["diagnosis_total"] != 16:
        hard_fails.append(
            f"only {result['diagnosis_total']} of 16 cases in the kept set")
    if result["diagnosis_accuracy"] < 1.0:
        hard_fails.append("diagnosis accuracy below 1.0 on the frozen set")
    if leak_count:
        hard_fails.append(f"{leak_count} dropped keys survived governance")

    evidence_correct = sum(1 for r in result["cases"] if r["evidence_ok"])
    out = {
        "scenario": dataset["scenario"]["name"],
        "traces_total": result["traces_total"],
        "traces_kept": result["traces_kept"],
        "diagnosis_accuracy": result["diagnosis_accuracy"],
        "diagnosis_correct": result["diagnosis_correct"],
        "diagnosis_total": result["diagnosis_total"],
        "evidence_accuracy": (round(evidence_correct / result["diagnosis_total"], 4)
                              if result["diagnosis_total"] else 0.0),
        "telemetry_completeness": result["completeness"]["rate"],
        "sampling_integrity": result["sampling"]["sampling_integrity"],
        "error_traces_total": result["sampling"]["error_traces_total"],
        "error_traces_kept": result["sampling"]["error_traces_kept"],
        "kept_by_reason": result["sampling"]["kept_by_reason"],
        "governance_violations": result["governance"]["violation_count"],
        "slos": result["slos"],
        "cases": result["cases"],
        "hard_fails": hard_fails,
        "gate": "FAIL" if hard_fails else "PASS",
    }
    (HERE / "otel_results.json").write_text(json.dumps(out, indent=1))
    print(f"diagnosis {out['diagnosis_correct']}/{out['diagnosis_total']} "
          f"(evidence {evidence_correct}/{out['diagnosis_total']}), "
          f"completeness {out['telemetry_completeness']}, "
          f"sampling integrity {out['sampling_integrity']}, "
          f"kept {out['traces_kept']}/{out['traces_total']}, "
          f"governance drops {out['governance_violations']}, "
          f"gate {out['gate']}")
    if hard_fails:
        for fail in hard_fails:
            print(f"HARD FAIL: {fail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
