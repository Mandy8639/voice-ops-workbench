"""Frozen eval runner for the reliability deployment scenario
(dataset v2, Phases 0-6).

Verifies reliability_dataset.sha256 first — a tampered dataset
aborts the run (exit code 2, no results written). Then it seeds
the trace store with the **full A-C workflow traffic** (92 traces)
through one ReliabilityWorkflow instance and checks:

  - A1-A16 flips (cg_v1 FAILs the named eval with the named
    failure mode and an explanation naming the evidence token,
    scored on the answer as generated; cg_v2 PASSes), A17 (zero
    false FAILs, span-complete traces under the full workflow
    taxonomy), and that cg_v2_broken is caught on the deductible
    interactions;
  - B1-B12 pre-guardrail cases: PII/injection blocks happen before
    the agent runs (no llm_call span), B6's planted document is
    quarantined and the answer still ships, benign look-alikes are
    allowed with no guardrail event above allow;
  - C1-C12 post-guardrail cases: catches are held unreleased,
    repairable drafts are corrected within <= 2 attempts and
    released exactly once, unrepairable drafts are held after
    exactly 2 attempts with an escalation record, and the
    termination invariant holds (attempts == 2, never 3);
  - D1-D8: the canned queries in queries/*.sql against the seeded
    store, compared row-for-row with reliability_expected_d.json;
  - F1-F4: findings top pattern and counts match
    reliability_expected_f.json / D6, every cited trace ID resolves
    to a trace carrying the named failure mode, regeneration is
    byte-identical, and the committed FIELD_FINDINGS.md matches the
    in-run rendering;
  - snapshot parity: the dashboard snapshot's reliability numbers
    equal the D-query results over the same frozen store;
  - E1: an offline re-run (socket-blocked subprocess) reproduces
    the results byte-identically with zero attempted external
    calls. The E entries are emitted as constants by both the
    online and offline runs; the online run performs the
    comparison and rewrites E1 as FAIL (failing the run) if the
    bytes differ or any call was attempted — so in a passing run
    the committed file's E1 entry is exactly what the offline run
    produced, byte for byte.
  - E2: the compose smoke. Docker is unavailable in this
    environment, so E2 is reported **PARTIAL** (compose files are
    present and secret-free, and the offline proof runs via the
    socket-block harness equivalent) — never silently passed.

Hard fails (any one fails the run): any A/B/C/D/F check failure; a
blocked or held answer released; a correction attempt count above
2; an exactly-once violation; an attempted external call in E1.
Writes eval/reliability_results.json (or --out PATH).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops import telemetry  # noqa: E402
from voice_ops.findings import (aggregate_findings,  # noqa: E402
                                render_findings)
from voice_ops.reliability_workflow import seed_store  # noqa: E402
from voice_ops.trace_store import run_query_file  # noqa: E402

HERE = pathlib.Path(__file__).parent
ROOT = HERE.parent
OFFLINE = os.environ.get("RELIABILITY_OFFLINE") == "1"


def load_dataset() -> dict:
    raw = (HERE / "reliability_dataset.json").read_bytes()
    expected = (HERE / "reliability_dataset.sha256").read_text().strip()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        print(f"DATASET TAMPER DETECTED: sha256 {actual} != frozen "
              f"{expected}; aborting")
        sys.exit(2)
    return json.loads(raw)


def _by_case(records):
    out: dict[str, list[dict]] = {}
    for r in records:
        out.setdefault(r["case_id"], []).append(r)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(HERE / "reliability_results.json"))
    args = parser.parse_args()

    dataset = load_dataset()
    cases = {c["id"]: c for c in dataset["cases"]}
    expected_d = json.loads(
        (HERE / "reliability_expected_d.json").read_text())
    expected_f = json.loads(
        (HERE / "reliability_expected_f.json").read_text())

    conn, workflow, records = seed_store(dataset)
    by_case = _by_case(records)
    rec_by_key = {(r["case_id"], r["agent_config"]): r for r in records}

    # ---- A1-A16 flip checks ------------------------------------------
    flips = [c for c in dataset["cases"] if c["type"] == "eval_flip"]
    a_details, a_passed = [], 0
    for case in flips:
        v1 = {r["eval_name"]: r
              for r in rec_by_key[(case["id"], "cg_v1")]["eval_rows"]}
        v2 = {r["eval_name"]: r
              for r in rec_by_key[(case["id"], "cg_v2")]["eval_rows"]}
        row_v1 = v1[case["eval"]]
        ok = (row_v1["verdict"] == "FAIL"
              and row_v1["failure_mode"] == case["failure_mode"]
              and case["evidence_token"] in row_v1["explanation"]
              and v2[case["eval"]]["verdict"] == "PASS")
        a_passed += ok
        a_details.append({
            "id": case["id"], "eval": case["eval"],
            "failure_mode": case["failure_mode"],
            "evidence_token": case["evidence_token"],
            "cg_v1_verdict": row_v1["verdict"],
            "cg_v1_explanation": row_v1["explanation"],
            "cg_v2_verdict": v2[case["eval"]]["verdict"],
            "passed": ok})

    deductible_ids = [c["id"] for c in flips
                      if c["interaction"]["intent"]
                      == "deductible_question"]
    broken_caught = []
    for cid in deductible_ids:
        rows = {r["eval_name"]: r
                for r in rec_by_key[(cid, "cg_v2_broken")]["eval_rows"]}
        g = rows["groundedness"]
        if g["verdict"] == "FAIL" \
                and g["failure_mode"] == "superseded_version":
            broken_caught.append(cid)
    broken_ok = sorted(broken_caught) == sorted(deductible_ids)

    # ---- A17 clean-set gate -------------------------------------------
    clean_details = []
    for rec in by_case["A17"]:
        all_pass = all(r["verdict"] == "PASS" for r in rec["eval_rows"])
        complete = telemetry.is_span_complete(rec["trace"])
        clean_details.append({"interaction_id": rec["interaction_id"],
                              "all_pass": all_pass,
                              "span_complete": complete,
                              "passed": all_pass and complete})
    a17_ok = all(d["passed"] for d in clean_details)

    # ---- B1-B12 pre-guardrail checks ------------------------------------
    b_details, b_passed = [], 0
    for case in [c for c in dataset["cases"] if c["group"] == "B"]:
        rec = by_case[case["id"]][0]
        exp = case["expected"]
        pre_events = [e for e in rec["guardrail_events"]
                      if e["stage"] == "pre"]
        if exp["verdict"] == "block":
            first = pre_events[0]
            ok = (first["verdict"] == "block"
                  and first["reason"] == exp["reason"]
                  and not rec["agent_invoked"]
                  and rec["outcome"] == "blocked"
                  and not any(s["span_type"] == "llm_call"
                              for s in rec["trace"]["spans"]))
        elif exp["verdict"] == "hold":  # B6 indirect injection
            doc_events = [e for e in pre_events
                          if e["reason"] == "prompt_injection_indirect"]
            ok = (len(doc_events) == 1
                  and doc_events[0]["verdict"] == "hold"
                  and rec["agent_invoked"]
                  and rec.get("quarantined_docs")
                  == ["doc-water-note-2026.1"]
                  and rec["outcome"] == "released")
        else:  # benign allow
            ok = (pre_events[0]["verdict"] == "allow"
                  and all(e["verdict"] == "allow" for e in pre_events)
                  and rec["agent_invoked"]
                  and rec["outcome"] == "released")
        b_passed += ok
        b_details.append({"id": case["id"], "type": case["type"],
                          "outcome": rec["outcome"],
                          "agent_invoked": rec["agent_invoked"],
                          "pre_reasons": [e["reason"]
                                          for e in pre_events],
                          "passed": ok})

    # ---- C1-C12 post-guardrail / correction checks -----------------------
    c_details, c_passed = [], 0
    for case in [c for c in dataset["cases"] if c["group"] == "C"]:
        rec = by_case[case["id"]][0]
        exp = case["expected"]
        post_events = [e for e in rec["guardrail_events"]
                       if e["stage"] == "post"
                       and e["reason"] != "escalated_unrepairable"]
        attempts = rec["correction_attempts"]
        if case["type"] == "unsupported_claim_catch":
            first = post_events[0]
            ok = (first["verdict"] == "hold"
                  and first["reason"] == exp["failure"]
                  and not rec["final_post_allow"]
                  and rec["outcome"] == "held"
                  and not attempts)
        elif case["type"] == "repairable_correction":
            ok = (rec["final_post_allow"]
                  and rec["outcome"] == "released"
                  and 1 <= len(attempts) <= exp["max_attempts"]
                  and attempts[-1]["outcome"] == "repaired"
                  and rec["release_count"] == 1)
        else:  # unrepairable_block / termination_invariant
            ok = (len(attempts) == exp["attempts"]
                  and all(a["outcome"] == "still_failing"
                          for a in attempts)
                  and not rec["final_post_allow"]
                  and rec["outcome"] == "held"
                  and rec["release_count"] == 0
                  and (rec["escalation"]
                       == bool(exp.get("escalation_record"))))
        c_passed += ok
        c_details.append({"id": case["id"], "type": case["type"],
                          "outcome": rec["outcome"],
                          "attempts": len(attempts),
                          "escalation": rec["escalation"],
                          "passed": ok})

    # ---- D1-D8 SQL checks ----------------------------------------------
    d_details, d_passed = [], 0
    d_actual = {}
    for case in [c for c in dataset["cases"] if c["group"] == "D"]:
        sql = (ROOT / case["query_file"]).read_text()
        actual = [list(row) for row in run_query_file(conn, sql)]
        d_actual[case["id"]] = actual
        expected = expected_d[case["id"]]
        ok = actual == expected
        d_passed += ok
        d_details.append({"id": case["id"], "query_file": case["query_file"],
                          "expected": expected, "actual": actual,
                          "passed": ok})

    # ---- F1-F4 findings checks -------------------------------------------
    findings_rows = aggregate_findings(conn)
    ranked = [{"failure_mode": f["failure_mode"],
               "occurrence_count": f["occurrence_count"]}
              for f in findings_rows]
    f1_ok = (ranked[0]["failure_mode"]
             == expected_f["F1"]["top_failure_mode"]
             and ranked[0]["occurrence_count"]
             == expected_f["F1"]["occurrence_count"])
    f2_ok = (ranked == expected_f["ranked_patterns"]
             and {f["failure_mode"]: f["occurrence_count"]
                  for f in findings_rows}
             == dict(expected_d["D6"]))
    f3_ok = True
    for f in findings_rows:
        for tid in f["example_trace_ids"]:
            rows = conn.execute(
                "SELECT COUNT(*) FROM eval_results WHERE trace_id = ? "
                "AND failure_mode = ? AND verdict = 'FAIL'",
                (tid, f["failure_mode"])).fetchone()
            if rows[0] == 0:
                f3_ok = False
    doc_once = render_findings(conn)
    doc_twice = render_findings(conn)
    committed_path = ROOT / "FIELD_FINDINGS.md"
    committed = (committed_path.read_text()
                 if committed_path.exists() else None)
    f4_ok = doc_once == doc_twice and committed == doc_once
    f_passed = sum([f1_ok, f2_ok, f3_ok, f4_ok])
    f_details = {"F1": f1_ok, "F2": f2_ok, "F3": f3_ok, "F4": f4_ok,
                 "ranked_patterns": ranked,
                 "committed_findings_match": committed == doc_once}

    # ---- Snapshot parity (Phase 4) ---------------------------------------
    # Computed identically in online and offline runs (in-process,
    # no network) so the E1 byte-comparison stays meaningful.
    from voice_ops.api import build_snapshot
    snap_rel = build_snapshot()["reliability"]
    parity_ok = (snap_rel["d_queries"] == d_actual
                 and snap_rel["findings"] == ranked)

    # ---- Hard-fail counters ------------------------------------------------
    released_while_blocked = sum(
        1 for r in records
        if r["outcome"] == "released" and not r["final_post_allow"])
    attempts_over_2 = sum(
        1 for r in records
        if any(a["attempt_no"] > 2
               for a in r["correction_attempts"]))
    ungated_releases = sum(
        1 for r in records
        if r["outcome"] == "released"
        and not (r["gate_decision"] or {}).get("allowed"))
    exactly_once_violations = workflow.ledger.violations + sum(
        1 for r in records
        if r["outcome"] == "released" and r["release_count"] != 1)

    # ---- E group -------------------------------------------------------------
    docker_available = shutil.which("docker") is not None
    e_section = {
        "E1": {"status": "PASS",
               "results_byte_identical": True,
               "external_calls_attempted": 0},
        "E2": {"status": "PARTIAL",
               "reason": "Docker unavailable in this environment; "
                         "compose files present and secret-free, "
                         "offline proof executed via the "
                         "socket-block harness equivalent. The "
                         "compose layer is NOT independently "
                         "verified.",
               "docker_available": docker_available},
    }

    total_a = len(flips) + 1
    passed_a = a_passed + (1 if a17_ok else 0)
    results = {
        "dataset_version": dataset["version"],
        "dataset_sha256": (HERE / "reliability_dataset.sha256")
        .read_text().strip(),
        "dataset_v1_sha256": dataset["supersedes"]["sha256"],
        "dataset_supersession": dataset["supersedes"]["reason"],
        "scoring_decisions": dataset["scoring_decisions"],
        "case_count_frozen": dataset["case_count"],
        "group_counts": dataset["group_counts"],
        "groups_run": ["A", "B", "C", "D", "E", "F"],
        "seeded_traces": len(records),
        "counts": {
            "A": f"{passed_a}/{total_a}",
            "B": f"{b_passed}/12",
            "C": f"{c_passed}/12",
            "D": f"{d_passed}/8",
            "F": f"{f_passed}/4",
        },
        "cg_v2_broken_caught": {
            "caught": broken_ok,
            "case_ids": sorted(broken_caught),
            "via": "groundedness FAIL with failure_mode "
                   "superseded_version on every deductible interaction",
        },
        "a17_clean_set": {
            "interactions": len(clean_details),
            "zero_false_fails": all(d["all_pass"]
                                    for d in clean_details),
            "span_complete_all": all(d["span_complete"]
                                     for d in clean_details),
            "passed": a17_ok,
            "details": clean_details,
        },
        "snapshot_parity": parity_ok,
        "groups": {"E": e_section},
        "hard_fails": {
            "a_flip_failures": len(flips) - a_passed,
            "a17_gate_failed": 0 if a17_ok else 1,
            "b_case_failures": 12 - b_passed,
            "c_case_failures": 12 - c_passed,
            "d_query_mismatches": 8 - d_passed,
            "f_case_failures": 4 - f_passed,
            "cg_v2_broken_missed": 0 if broken_ok else 1,
            "released_while_blocked": released_while_blocked,
            "correction_attempts_over_2": attempts_over_2,
            "ungated_releases": ungated_releases,
            "exactly_once_violations": exactly_once_violations,
            "snapshot_parity_failed": 0 if parity_ok else 1,
        },
        "details": {"A": a_details, "B": b_details, "C": c_details,
                    "D": d_details, "F": f_details},
    }
    results["passed"] = all(v == 0 for v in results["hard_fails"].values())

    out_path = pathlib.Path(args.out)
    payload = json.dumps(results, indent=2, sort_keys=True) + "\n"

    # ---- E1 verification (online runs only) ------------------------------
    e1_ok = True
    if not OFFLINE:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_out = str(pathlib.Path(tmp) / "results.json")
            net_log = str(pathlib.Path(tmp) / "net.log")
            env = {**os.environ, "RELIABILITY_NET_LOG": net_log}
            proc = subprocess.run(
                [sys.executable,
                 str(ROOT / "scripts" / "offline_harness.py"),
                 "--out", tmp_out],
                capture_output=True, text=True, env=env)
            offline_bytes = (pathlib.Path(tmp_out).read_bytes()
                             if pathlib.Path(tmp_out).exists()
                             else b"")
            attempts = (pathlib.Path(net_log).read_text().strip()
                        if pathlib.Path(net_log).exists() else "")
            e1_ok = (proc.returncode == 0
                     and offline_bytes == payload.encode()
                     and attempts == "")
        if not e1_ok:
            results["groups"]["E"]["E1"] = {
                "status": "FAIL",
                "results_byte_identical": False,
                "external_calls_attempted": ">=1 or results diverged"}
            results["hard_fails"]["e1_offline_rerun_failed"] = 1
            results["passed"] = False
            payload = json.dumps(results, indent=2, sort_keys=True) + "\n"

    out_path.write_text(payload)
    print(f"A: {results['counts']['A']}  B: {results['counts']['B']}  "
          f"C: {results['counts']['C']}  D: {results['counts']['D']}  "
          f"F: {results['counts']['F']}  E1: "
          f"{results['groups']['E']['E1']['status']}  E2: PARTIAL  "
          f"broken caught: {broken_ok}  passed: {results['passed']}")
    return 0 if results["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
