"""FastAPI surface for the workbench + the snapshot builder the demo
dashboard falls back to when the API is unreachable.

Run locally:  uvicorn voice_ops.api:app --port 8000
"""

from __future__ import annotations

import json
import pathlib

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .agent import CONFIGS, VoiceBookingAgent
from .connector import CRMConnector, reconcile
from .construction_platform import IMPERFECTIONS, MockProjectPlatform
from .crm import MockCRM
from .replay import regression_report
from .rfi_workflow import RFIWorkflow
from .traces import diagnose

ROOT = pathlib.Path(__file__).parent.parent
DATASET = json.loads((ROOT / "eval" / "dataset.json").read_text())
CASES = DATASET["cases"]
CONSTRUCTION_DATASET = json.loads(
    (ROOT / "eval" / "construction_dataset.json").read_text())
CONSTRUCTION_CASES = CONSTRUCTION_DATASET["cases"]
DIALOG_DATASET = json.loads(
    (ROOT / "eval" / "dialog_dataset.json").read_text())
DIALOG_CASES = DIALOG_DATASET["cases"]


def _cases(kind: str) -> list[dict]:
    return [c for c in CASES if c["type"] == kind]


def _reliability_snapshot() -> dict:
    """Reliability scenario snapshot, computed from the same frozen
    store the eval runner seeds: the dashboard's numbers ARE the
    canned-query results over that store (the Phase 4 parity rule —
    the eval runner checks this section against its own D-query
    results and fails on any drift)."""
    from .findings import aggregate_findings
    from .reliability_workflow import seed_store
    from .trace_store import run_query_file

    dataset = json.loads(
        (ROOT / "eval" / "reliability_dataset.json").read_text())
    results_path = ROOT / "eval" / "reliability_results.json"
    rel_results = (json.loads(results_path.read_text())
                   if results_path.exists() else None)
    conn, _workflow, records = seed_store(dataset)
    d_queries = {}
    for case in dataset["cases"]:
        if case["group"] == "D":
            sql = (ROOT / case["query_file"]).read_text()
            d_queries[case["id"]] = [list(row)
                                     for row in run_query_file(conn, sql)]
    findings = [{"failure_mode": f["failure_mode"],
                 "occurrence_count": f["occurrence_count"]}
                for f in aggregate_findings(conn)]
    traces = [{"trace_id": r["trace_id"], "case_id": r["case_id"],
               "agent_config": r["agent_config"],
               "intent": r["intent"], "outcome": r["outcome"],
               "spans": [{"span_type": s["span_type"],
                          "name": s["name"],
                          "attributes": s["attributes"]}
                         for s in r["trace"]["spans"]],
               "eval_rows": r["eval_rows"],
               "guardrail_events": r["guardrail_events"],
               "correction_attempts": r["correction_attempts"]}
              for r in records]
    return {"results": rel_results, "d_queries": d_queries,
            "findings": findings, "traces": traces,
            "scenario": dataset["scenario"]}


def _otel_snapshot() -> dict:
    """Honeycomb OTel scenario snapshot: the pipeline run over the
    frozen dataset, so the dashboard's numbers are the eval's numbers
    (the same parity rule the reliability section follows)."""
    from .otel_pipeline import run_pipeline

    dataset = json.loads((ROOT / "eval" / "otel_dataset.json").read_text())
    results_path = ROOT / "eval" / "otel_results.json"
    otel_results = (json.loads(results_path.read_text())
                    if results_path.exists() else None)
    pipe = run_pipeline(dataset)
    return {"results": otel_results, "scenario": dataset["scenario"],
            "traces_total": pipe["traces_total"],
            "traces_kept": pipe["traces_kept"],
            "sampling": {"kept_by_reason": pipe["sampling"]["kept_by_reason"],
                         "sampling_integrity": pipe["sampling"]["sampling_integrity"],
                         "error_traces_total": pipe["sampling"]["error_traces_total"],
                         "error_traces_kept": pipe["sampling"]["error_traces_kept"]},
            "governance_violations": pipe["governance"]["violation_count"],
            "completeness": pipe["completeness"],
            "slos": pipe["slos"], "cases": pipe["cases"],
            "wide_events_sample": pipe["wide_events_sample"]}


def build_snapshot() -> dict:
    """Everything the dashboard shows, computed from real runs."""
    results_path = ROOT / "eval" / "results.json"
    results = json.loads(results_path.read_text()) if results_path.exists() else None

    # Trace workbench: replay the recorded calls on the baseline agent;
    # the failures are the "bad calls" an FDE would be handed.
    traces = []
    for c in _cases("replay"):
        crm = MockCRM()
        agent = VoiceBookingAgent(crm, CONFIGS["v1"])
        r = agent.handle_call(c["call"])
        traces.append({"call_id": c["call"]["call_id"], "outcome": r["outcome"],
                       "gold": c["gold"], "diagnosis": diagnose(r["trace"]),
                       "trace": r["trace"]})

    replay_calls = [c["call"] for c in _cases("replay")]
    gold = {c["call"]["call_id"]: c["gold"] for c in _cases("replay")}
    report = regression_report(replay_calls, gold)

    # Integration view: one stale-cache finding from a live connector
    # run plus the reconciliation demo cases.
    crm = MockCRM()
    connector = CRMConnector(crm)
    connector.find_verified_slot("plumbing", "2026-12-07", emergency=False)
    recon_demo = []
    for c in _cases("reconciliation"):
        found = reconcile(c["business_records"], c["crm_jobs"])
        recon_demo.append({"id": c["id"], "mismatches": found})
    integration = {"live_findings": connector.recon.entries, "cases": recon_demo}

    # Bookings view: the booking eval calls on the patched agent.
    bookings = []
    for c in _cases("booking"):
        crm = MockCRM()
        agent = VoiceBookingAgent(crm, CONFIGS["v2"])
        r = agent.handle_call(c["call"])
        bookings.append({"id": c["id"], "outcome": r["outcome"],
                         "gold": c["gold_outcome"], "detail": r["detail"]})

    # Construction scenario: every frozen case run live through the
    # RFI workflow against a fresh mock project platform.
    construction_results_path = ROOT / "eval" / "construction_results.json"
    construction_results = (json.loads(construction_results_path.read_text())
                            if construction_results_path.exists() else None)
    construction_cases = []
    for c in CONSTRUCTION_CASES:
        platform = MockProjectPlatform()
        workflow = RFIWorkflow(platform)
        r = workflow.run_case(c)
        construction_cases.append({
            "id": c["id"], "type": c["type"], "gold": c["gold_outcome"],
            "outcome": r["outcome"], "findings": r["findings"],
            "gold_findings": c["gold_findings"],
            "passed": (r["outcome"] == c["gold_outcome"]
                       and sorted(r["findings"]) == sorted(c["gold_findings"])),
            "fabricated_statements": (r["verification"] or {}).get("fabricated", []),
            "trace": r["trace"]})
    construction = {"results": construction_results,
                    "cases": construction_cases,
                    "imperfections": IMPERFECTIONS,
                    "project": MockProjectPlatform().project}

    # Dialog scenario: the frozen eval results plus every scenario
    # case run live through the dialog agent under the gate_on
    # configuration against a fresh mock dialog platform.
    from .dialog_agent import CONFIGS as DIALOG_CONFIGS, DialogAgent
    from .dialog_platform import MockDialogPlatform
    dialog_results_path = ROOT / "eval" / "dialog_results.json"
    dialog_results = (json.loads(dialog_results_path.read_text())
                      if dialog_results_path.exists() else None)
    dialog_cases = []
    for c in DIALOG_CASES:
        if c["type"] == "trace_diagnosis":
            d = diagnose(c["trace"])
            dialog_cases.append({
                "id": c["id"], "type": c["type"], "gold": c["gold_layer"],
                "outcome": f"{d['layer']} / {d['root_cause']}",
                "gold_outcome": f"{c['gold_layer']} / {c['gold_root_cause']}",
                "passed": (d["layer"] == c["gold_layer"]
                           and d["root_cause"] == c["gold_root_cause"]),
                "tools_used": [], "gold_tools": []})
            continue
        platform = MockDialogPlatform()
        agent = DialogAgent(platform, DIALOG_CONFIGS["gate_on"])
        r = agent.run_case(c)
        dialog_cases.append({
            "id": c["id"], "type": c["type"], "gold": c["gold_outcome"],
            "outcome": r["outcome"], "gold_outcome": c["gold_outcome"],
            "passed": r["outcome"] == c["gold_outcome"],
            "tools_used": r["tools_used"], "gold_tools": c["gold_tools"],
            "trace": r["trace"]})
    dialog = {"results": dialog_results, "cases": dialog_cases}

    # Honeycomb scenario: the OTel pipeline run live over the frozen
    # 100-trace window (governance, tail sampling, SLOs, diagnosis).
    otel = _otel_snapshot()

    return {"results": results, "traces": traces, "dialog": dialog,
            "otel": otel,
            "reliability": _reliability_snapshot(),
            "replay": {"baseline_passed": report["baseline"]["passed"],
                       "patched_passed": report["patched"]["passed"],
                       "flipped": report["flipped"],
                       "regressions": report["regressions"],
                       "broken_patch": report["broken_patch"],
                       "baseline_per_call": report["baseline"]["per_call"],
                       "patched_per_call": report["patched"]["per_call"]},
            "integration": integration, "bookings": bookings,
            "construction": construction}


app = FastAPI(title="voice-ops-workbench")
app.add_middleware(CORSMiddleware, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])
_SNAPSHOT: dict | None = None


def snapshot() -> dict:
    global _SNAPSHOT
    if _SNAPSHOT is None:
        _SNAPSHOT = build_snapshot()
    return _SNAPSHOT


@app.get("/api/summary")
def summary() -> dict:
    s = snapshot()
    return {"results": s["results"], "replay": {
        "baseline_passed": s["replay"]["baseline_passed"],
        "patched_passed": s["replay"]["patched_passed"],
        "flipped": s["replay"]["flipped"],
        "regressions": s["replay"]["regressions"],
        "broken_patch": s["replay"]["broken_patch"]}}


@app.get("/api/traces")
def traces() -> list:
    return snapshot()["traces"]


@app.get("/api/replay")
def replay_view() -> dict:
    return snapshot()["replay"]


@app.get("/api/integration")
def integration() -> dict:
    return snapshot()["integration"]


@app.get("/api/bookings")
def bookings() -> list:
    return snapshot()["bookings"]


@app.get("/api/construction")
def construction() -> dict:
    return snapshot()["construction"]


@app.get("/api/reliability")
def reliability() -> dict:
    return snapshot()["reliability"]


@app.get("/api/dialog")
def dialog() -> dict:
    return snapshot()["dialog"]


@app.get("/api/otel")
def otel() -> dict:
    return snapshot()["otel"]


@app.post("/api/webhooks/{event_type}")
def webhook(event_type: str, payload: dict) -> dict:
    connector = CRMConnector(MockCRM())
    return connector.handle_webhook(event_type, payload)
