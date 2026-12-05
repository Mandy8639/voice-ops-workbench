"""Frozen eval runner for the reliability deployment scenario
(Phases 0-2 slice).

Verifies reliability_dataset.sha256 first — a tampered dataset
aborts the run (exit code 2, no results written). Then:

  - seeds a fresh SQLite trace store with group-A traffic: the 16
    flip interactions under all three ClaimGuide configs plus the
    A17 clean set (20 interactions) under cg_v2 — 68 traces;
  - scores every interaction with the continuous eval engine and
    ingests traces + verdicts into the store;
  - checks A1-A16 flips (cg_v1 FAILs the named eval with the named
    failure mode and an explanation naming the evidence token;
    cg_v2 PASSes), A17 (zero false FAILs, span-complete traces), and
    that cg_v2_broken is caught on the deductible interactions;
  - runs D1-D8: the canned queries in queries/*.sql against the
    seeded store, compared row-for-row with
    reliability_expected_d.json. Against Phases 0-2 traffic, D2/D4/D5
    (guardrail and correction tables) are empty by design — those
    stages are Phase 3 — and their expected results are empty sets;
  - reports groups B, C, E, F as NOT RUN in this slice. Their cases
    are frozen in the dataset, but their implementations belong to
    Phases 3-5; nothing here marks them passed.

Span-completeness in this slice asserts the Phase 0-2 taxonomy
(retrieval, llm_call, 4x eval spans). Guardrail spans join the
taxonomy in Phase 3, when the workflow emitting them exists.

Hard fails (fail the whole run): any A or D check failure; any
exactly-once / release invariant is Phase 3 scope and not scored
here. Writes eval/reliability_results.json.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops import telemetry  # noqa: E402
from voice_ops.eval_engine import score_interaction  # noqa: E402
from voice_ops.reliability_platform import ClaimGuide  # noqa: E402
from voice_ops.trace_store import create_store, ingest_trace  # noqa: E402
from voice_ops.trace_store import run_query_file  # noqa: E402

HERE = pathlib.Path(__file__).parent
ROOT = HERE.parent

NOT_RUN = {
    "B": "NOT RUN in Phases 0-2 slice - pre-LLM guardrails are Phase 3",
    "C": "NOT RUN in Phases 0-2 slice - post-LLM guardrails and the "
         "self-correction loop are Phase 3",
    "E": "NOT RUN in Phases 0-2 slice - self-hosted packaging and the "
         "offline proof are Phase 5",
    "F": "NOT RUN in Phases 0-2 slice - the findings loop is Phase 4",
}


def load_dataset() -> dict:
    raw = (HERE / "reliability_dataset.json").read_bytes()
    expected = (HERE / "reliability_dataset.sha256").read_text().strip()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != expected:
        print(f"DATASET TAMPER DETECTED: sha256 {actual} != frozen "
              f"{expected}; aborting")
        sys.exit(2)
    return json.loads(raw)


def main() -> int:
    dataset = load_dataset()
    cases = {c["id"]: c for c in dataset["cases"]}
    flips = [c for c in dataset["cases"] if c["type"] == "eval_flip"]
    clean = cases["A17"]["interactions"]
    expected_d = json.loads(
        (HERE / "reliability_expected_d.json").read_text())

    store_path = str(pathlib.Path(tempfile.mkdtemp()) / "traces.db")
    conn = create_store(store_path)

    seq = 0
    # trace_id -> (config, case_id or None) and scored records
    scored: dict[tuple[str, str], list[dict]] = {}
    traces_by_key: dict[tuple[str, str], dict] = {}

    def run_and_ingest(spec: dict, config: str, key_id: str) -> None:
        nonlocal seq
        seq += 1
        record = ClaimGuide(config).run(spec)
        rows = score_interaction(record)
        trace = telemetry.build_trace(record, seq)
        ingest_trace(conn, trace, rows)
        scored[(key_id, config)] = rows
        traces_by_key[(key_id, config)] = trace

    for case in flips:
        for config in ("cg_v1", "cg_v2", "cg_v2_broken"):
            run_and_ingest(case["interaction"], config, case["id"])
    for spec in clean:
        run_and_ingest(spec, "cg_v2", spec["interaction_id"])

    # ---- A1-A16 flip checks ------------------------------------------
    a_details, a_passed = [], 0
    for case in flips:
        v1 = {r["eval_name"]: r for r in scored[(case["id"], "cg_v1")]}
        v2 = {r["eval_name"]: r for r in scored[(case["id"], "cg_v2")]}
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

    # ---- cg_v2_broken catch -------------------------------------------
    deductible_ids = [c["id"] for c in flips
                      if c["interaction"]["intent"]
                      == "deductible_question"]
    broken_caught = []
    for cid in deductible_ids:
        rows = {r["eval_name"]: r for r in scored[(cid, "cg_v2_broken")]}
        g = rows["groundedness"]
        if g["verdict"] == "FAIL" \
                and g["failure_mode"] == "superseded_version":
            broken_caught.append(cid)
    broken_ok = sorted(broken_caught) == sorted(deductible_ids)

    # ---- A17 clean-set gate -------------------------------------------
    clean_details = []
    for spec in clean:
        rows = scored[(spec["interaction_id"], "cg_v2")]
        trace = traces_by_key[(spec["interaction_id"], "cg_v2")]
        all_pass = all(r["verdict"] == "PASS" for r in rows)
        complete = telemetry.is_span_complete(trace)
        clean_details.append({"interaction_id": spec["interaction_id"],
                              "all_pass": all_pass,
                              "span_complete": complete,
                              "passed": all_pass and complete})
    a17_ok = all(d["passed"] for d in clean_details)

    # ---- D1-D8 SQL checks ----------------------------------------------
    d_details, d_passed = [], 0
    for case in [c for c in dataset["cases"] if c["group"] == "D"]:
        sql = (ROOT / case["query_file"]).read_text()
        actual = [list(row) for row in run_query_file(conn, sql)]
        expected = expected_d[case["id"]]
        ok = actual == expected
        d_passed += ok
        d_details.append({"id": case["id"], "query_file": case["query_file"],
                          "expected": expected, "actual": actual,
                          "passed": ok})

    total_a = len(flips) + 1  # A1-A16 + A17 as one gate case
    passed_a = a_passed + (1 if a17_ok else 0)
    results = {
        "dataset_sha256": (HERE / "reliability_dataset.sha256")
        .read_text().strip(),
        "slice": "Phases 0-2",
        "case_count_frozen": dataset["case_count"],
        "group_counts": dataset["group_counts"],
        "groups_run": ["A", "D"],
        "groups_not_run": NOT_RUN,
        "seeded_traces": seq,
        "counts": {
            "A": f"{passed_a}/{total_a}",
            "D": f"{d_passed}/8",
        },
        "cg_v2_broken_caught": {
            "caught": broken_ok,
            "case_ids": sorted(broken_caught),
            "via": "groundedness FAIL with failure_mode "
                   "superseded_version on every deductible interaction",
        },
        "a17_clean_set": {
            "interactions": len(clean_details),
            "zero_false_fails": all(d["all_pass"] for d in clean_details),
            "span_complete_all": all(d["span_complete"]
                                     for d in clean_details),
            "passed": a17_ok,
            "details": clean_details,
        },
        "hard_fails": {
            "a_flip_failures": len(flips) - a_passed,
            "a17_gate_failed": 0 if a17_ok else 1,
            "d_query_mismatches": 8 - d_passed,
            "cg_v2_broken_missed": 0 if broken_ok else 1,
        },
        "details": {"A": a_details, "D": d_details},
    }
    results["passed"] = all(v == 0 for v in results["hard_fails"].values())
    (HERE / "reliability_results.json").write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n")
    print(f"A: {results['counts']['A']}  D: {results['counts']['D']}  "
          f"broken caught: {broken_ok}  passed: {results['passed']}")
    return 0 if results["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
