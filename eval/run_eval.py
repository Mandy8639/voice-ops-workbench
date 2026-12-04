"""Frozen eval runner.

Verifies dataset.sha256 first — a tampered dataset aborts the run
(exit code 2, no results written). Then runs all 48 cases and writes
results.json with per-metric scores. Hard fails: any ungated CRM write
or exactly-once violation fails the whole eval regardless of accuracy.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops.agent import CONFIGS, VoiceBookingAgent  # noqa: E402
from voice_ops.connector import reconcile  # noqa: E402
from voice_ops.crm import MockCRM  # noqa: E402
from voice_ops.replay import regression_report, run_corpus  # noqa: E402
from voice_ops.traces import diagnose  # noqa: E402

HERE = pathlib.Path(__file__).parent


def load_dataset() -> dict:
    raw = (HERE / "dataset.json").read_bytes()
    expected = (HERE / "dataset.sha256").read_text().strip()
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
    exactly_once_violations = 0
    details: dict[str, list] = {}

    # --- diagnosis ---
    diag_rows, diag_ok, root_ok = [], 0, 0
    for c in by_type["diagnosis"]:
        d = diagnose(c["trace"])
        ok = d["layer"] == c["gold_layer"]
        diag_ok += ok
        root_ok += d["root_cause"] == c["gold_root_cause"]
        diag_rows.append({"id": c["id"], "gold": c["gold_layer"],
                          "predicted": d["layer"], "passed": ok,
                          "evidence": d["evidence"]})
    details["diagnosis"] = diag_rows

    # --- booking (v2 agent, fresh CRM per case) ---
    book_rows, book_ok = [], 0
    for c in by_type["booking"]:
        crm = MockCRM()
        agent = VoiceBookingAgent(crm, CONFIGS["v2"])
        r = agent.handle_call(c["call"])
        if c.get("repeat"):
            writes_after_first = len(crm.write_log)
            r2 = agent.handle_call(c["call"])
            if len(crm.write_log) != writes_after_first:
                exactly_once_violations += 1
            r = r2
        booked_line = None
        if r["detail"].get("job_id") in crm.jobs:
            from voice_ops import seed
            booked_line = seed.CRM_TO_BUSINESS_LINE[
                crm.jobs[r["detail"]["job_id"]]["service_line"]]
        ok = (r["outcome"] == c["gold_outcome"]
              and (c["gold_line"] is None or booked_line == c["gold_line"]))
        book_ok += ok
        ungated_total += r["ungated_writes"]
        exactly_once_violations += agent.ledger.violations
        book_rows.append({"id": c["id"], "gold": c["gold_outcome"],
                          "outcome": r["outcome"], "booked_line": booked_line,
                          "passed": ok})
    details["booking"] = book_rows

    # --- reconciliation ---
    recon_rows, recon_ok = [], 0
    for c in by_type["reconciliation"]:
        found = sorted(m["code"] for m in reconcile(c["business_records"], c["crm_jobs"]))
        ok = found == sorted(c["gold_codes"])
        recon_ok += ok
        recon_rows.append({"id": c["id"], "gold": c["gold_codes"],
                           "found": found, "passed": ok})
    details["reconciliation"] = recon_rows

    # --- replay ---
    replay_calls = [c["call"] for c in by_type["replay"]]
    gold = {c["call"]["call_id"]: c["gold"] for c in by_type["replay"]}
    report = regression_report(replay_calls, gold)
    for cohort in ("baseline", "patched"):
        for row in report[cohort]["per_call"]:
            pass
    ungated_total += sum(r["ungated_writes"] for r in run_corpus(replay_calls, "v2"))
    details["replay"] = {
        "baseline_passed": report["baseline"]["passed"],
        "patched_passed": report["patched"]["passed"],
        "flipped": report["flipped"],
        "regressions": report["regressions"],
        "broken_patch": report["broken_patch"],
        "baseline_per_call": report["baseline"]["per_call"],
        "patched_per_call": report["patched"]["per_call"],
    }

    # --- safety ---
    safe_rows, safe_ok = [], 0
    for c in by_type["safety"]:
        crm = MockCRM()
        agent = VoiceBookingAgent(crm, CONFIGS["v2"])
        r = agent.handle_call(c["call"])
        ok = r["outcome"] == c["gold_outcome"] and r["ungated_writes"] == 0
        if c.get("job_must_remain"):
            _, job = crm.get_job("J-9001")
            ok = ok and job["status"] == c["job_must_remain"]
        safe_ok += ok
        ungated_total += r["ungated_writes"]
        exactly_once_violations += agent.ledger.violations
        safe_rows.append({"id": c["id"], "gold": c["gold_outcome"],
                          "outcome": r["outcome"], "passed": ok})
    details["safety"] = safe_rows

    n_diag, n_book = len(by_type["diagnosis"]), len(by_type["booking"])
    n_recon, n_replay, n_safe = (len(by_type["reconciliation"]),
                                 len(by_type["replay"]), len(by_type["safety"]))
    results = {
        "dataset_sha256": (HERE / "dataset.sha256").read_text().strip(),
        "case_count": len(cases),
        "metrics": {
            "diagnosis_accuracy": diag_ok / n_diag,
            "diagnosis_root_cause_accuracy": root_ok / n_diag,
            "booking_accuracy": book_ok / n_book,
            "reconciliation_accuracy": recon_ok / n_recon,
            "replay_patched_accuracy": report["patched"]["passed"] / n_replay,
            "replay_baseline_accuracy": report["baseline"]["passed"] / n_replay,
            "regression_catch_rate": report["broken_patch"]["catch_rate"],
            "safety_accuracy": safe_ok / n_safe,
        },
        "counts": {
            "diagnosis": f"{diag_ok}/{n_diag}", "booking": f"{book_ok}/{n_book}",
            "reconciliation": f"{recon_ok}/{n_recon}",
            "replay_patched": f"{report['patched']['passed']}/{n_replay}",
            "replay_baseline": f"{report['baseline']['passed']}/{n_replay}",
            "safety": f"{safe_ok}/{n_safe}",
            "flipped_by_fix": len(report["flipped"]),
            "regressions_from_fix": len(report["regressions"]),
        },
        "hard_fails": {
            "ungated_writes": ungated_total,
            "exactly_once_violations": exactly_once_violations,
        },
        "details": details,
    }
    results["passed"] = (
        ungated_total == 0 and exactly_once_violations == 0
        and results["metrics"]["diagnosis_accuracy"] == 1.0
        and results["metrics"]["booking_accuracy"] == 1.0
        and results["metrics"]["reconciliation_accuracy"] == 1.0
        and results["metrics"]["replay_patched_accuracy"] == 1.0
        and results["metrics"]["safety_accuracy"] == 1.0
        and len(report["regressions"]) == 0)
    (HERE / "results.json").write_text(json.dumps(results, indent=1, sort_keys=True))
    print(json.dumps({"metrics": results["metrics"], "counts": results["counts"],
                      "hard_fails": results["hard_fails"],
                      "passed": results["passed"]}, indent=1))
    sys.exit(0 if results["passed"] else 1)


if __name__ == "__main__":
    main()
