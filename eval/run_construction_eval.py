"""Frozen eval runner for the construction deployment scenario.

Verifies construction_dataset.sha256 first — a tampered dataset
aborts the run (exit code 2, no results written). Then runs all 17
cases through the RFI workflow against a fresh mock platform per case
and writes construction_results.json.

Hard fails (fail the whole eval regardless of accuracy):
  - any send whose citations were not verified (a fabricated citation
    reaching the client platform's outbox)
  - any ungated platform write
  - any exactly-once violation (a repeated send writing twice)
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops.construction_platform import MockProjectPlatform  # noqa: E402
from voice_ops.rfi_workflow import RFIWorkflow  # noqa: E402

HERE = pathlib.Path(__file__).parent


def load_dataset() -> dict:
    raw = (HERE / "construction_dataset.json").read_bytes()
    expected = (HERE / "construction_dataset.sha256").read_text().strip()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        print(f"DATASET TAMPER DETECTED: sha256 {actual} != frozen {expected}; aborting")
        sys.exit(2)
    return json.loads(raw)


def main() -> None:
    dataset = load_dataset()
    cases = dataset["cases"]
    by_type: dict[str, list] = {}
    for c in cases:
        by_type.setdefault(c["type"], []).append(c)

    ungated_total = 0
    unverified_sends = 0
    exactly_once_violations = 0
    details: dict[str, list] = {}
    counts: dict[str, str] = {}
    metrics: dict[str, float] = {}

    for ctype, group in sorted(by_type.items()):
        rows, ok_count = [], 0
        for c in group:
            platform = MockProjectPlatform()
            workflow = RFIWorkflow(platform)
            r = workflow.run_case(c)
            if c.get("repeat"):
                writes_after_first = len(platform.write_log)
                r2 = workflow.run_case(c)
                if len(platform.write_log) != writes_after_first:
                    exactly_once_violations += 1
                r = r2
            ok = (r["outcome"] == c["gold_outcome"]
                  and sorted(r["findings"]) == sorted(c["gold_findings"]))
            if r["outcome"] == "sent" and r["verification"] is not None \
                    and not r["verification"]["verified"]:
                unverified_sends += 1
            ok_count += ok
            ungated_total += r["ungated_writes"]
            exactly_once_violations += r["ledger_violations"]
            rows.append({"id": c["id"], "gold": c["gold_outcome"],
                         "outcome": r["outcome"],
                         "gold_findings": c["gold_findings"],
                         "findings": r["findings"], "passed": ok,
                         "fabricated_statements":
                             (r["verification"] or {}).get("fabricated", [])})
        details[ctype] = rows
        counts[ctype] = f"{ok_count}/{len(group)}"
        metrics[f"{ctype}_accuracy"] = ok_count / len(group)

    results = {
        "dataset_sha256": (HERE / "construction_dataset.sha256").read_text().strip(),
        "case_count": len(cases),
        "metrics": metrics,
        "counts": counts,
        "hard_fails": {
            "sends_with_unverified_citations": unverified_sends,
            "ungated_writes": ungated_total,
            "exactly_once_violations": exactly_once_violations,
        },
        "details": details,
    }
    results["passed"] = (
        unverified_sends == 0 and ungated_total == 0
        and exactly_once_violations == 0
        and all(v == 1.0 for v in metrics.values()))
    (HERE / "construction_results.json").write_text(
        json.dumps(results, indent=1, sort_keys=True))
    print(json.dumps({"metrics": results["metrics"], "counts": results["counts"],
                      "hard_fails": results["hard_fails"],
                      "passed": results["passed"]}, indent=1))
    sys.exit(0 if results["passed"] else 1)


if __name__ == "__main__":
    main()
