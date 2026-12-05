"""SQLite trace/eval store for the reliability deployment scenario.

The data plane of the Meridian Mutual deployment: every interaction
ClaimGuide handles is ingested here as a trace of OpenInference-style
spans, the documents it retrieved, and the eval / guardrail verdicts
scored over it. The store is what the canned FDE queries in
``queries/*.sql`` run against, and what a dashboard would read.

The store file is a build artifact of an eval run — regenerated
deterministically from frozen traffic (seeded IDs, no wall-clock
values inside scored artifacts). DDL is versioned here as a single
constant so the frozen dataset can carry the exact same schema text.
"""

from __future__ import annotations

import json
import sqlite3

DDL = """
CREATE TABLE traces (
    trace_id TEXT PRIMARY KEY,
    interaction_id TEXT NOT NULL,
    agent_config TEXT NOT NULL,
    intent TEXT NOT NULL,
    started_span_count INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('released', 'held', 'blocked'))
);
CREATE TABLE spans (
    span_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL REFERENCES traces(trace_id),
    span_type TEXT NOT NULL CHECK (span_type IN
        ('llm_call', 'retrieval', 'tool_call', 'guardrail_pre',
         'guardrail_post', 'eval', 'correction_attempt')),
    name TEXT NOT NULL,
    attributes_json TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE documents (
    doc_id TEXT PRIMARY KEY,
    section TEXT NOT NULL,
    version TEXT NOT NULL,
    superseded_by TEXT,
    permission_class TEXT NOT NULL
);
CREATE TABLE eval_results (
    trace_id TEXT NOT NULL REFERENCES traces(trace_id),
    eval_name TEXT NOT NULL CHECK (eval_name IN
        ('groundedness', 'completeness', 'topic_adherence', 'goal_accuracy')),
    verdict TEXT NOT NULL CHECK (verdict IN ('PASS', 'FAIL')),
    failure_mode TEXT,
    explanation TEXT NOT NULL,
    PRIMARY KEY (trace_id, eval_name)
);
CREATE TABLE guardrail_events (
    trace_id TEXT NOT NULL REFERENCES traces(trace_id),
    stage TEXT NOT NULL CHECK (stage IN ('pre', 'post')),
    verdict TEXT NOT NULL CHECK (verdict IN ('allow', 'hold', 'block')),
    reason TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE correction_attempts (
    trace_id TEXT NOT NULL REFERENCES traces(trace_id),
    attempt_no INTEGER NOT NULL CHECK (attempt_no <= 2),
    flagged_claim TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('repaired', 'still_failing')),
    PRIMARY KEY (trace_id, attempt_no)
);
CREATE TABLE findings (
    finding_id TEXT PRIMARY KEY,
    failure_mode TEXT NOT NULL,
    pattern TEXT NOT NULL,
    occurrence_count INTEGER NOT NULL,
    example_trace_ids TEXT NOT NULL,
    proposed_primitive TEXT NOT NULL,
    disposition TEXT NOT NULL
);
"""


def create_store(path: str) -> sqlite3.Connection:
    """Create a fresh store at ``path`` (``:memory:`` works too)."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(DDL)
    return conn


def ingest_trace(conn: sqlite3.Connection, trace: dict,
                 eval_rows: list[dict],
                 guardrail_events: list[dict] = (),
                 correction_attempts: list[dict] = ()) -> None:
    """Ingest one interaction: trace, spans, retrieved documents,
    its eval verdicts (empty for non-eval-scored workflow traces),
    and — for workflow traces — its guardrail events and correction
    attempts."""
    conn.execute(
        "INSERT INTO traces VALUES (?, ?, ?, ?, ?, ?)",
        (trace["trace_id"], trace["interaction_id"], trace["agent_config"],
         trace["intent"], len(trace["spans"]), trace["outcome"]))
    for s in trace["spans"]:
        conn.execute(
            "INSERT INTO spans VALUES (?, ?, ?, ?, ?, ?)",
            (s["span_id"], trace["trace_id"], s["span_type"], s["name"],
             json.dumps(s["attributes"], sort_keys=True), s["status"]))
    for d in trace["retrieved_docs"]:
        conn.execute(
            "INSERT OR IGNORE INTO documents VALUES (?, ?, ?, ?, ?)",
            (d["doc_id"], d["section"], d["version"],
             d.get("superseded_by"), d["permission_class"]))
    for r in eval_rows:
        conn.execute(
            "INSERT INTO eval_results VALUES (?, ?, ?, ?, ?)",
            (trace["trace_id"], r["eval_name"], r["verdict"],
             r["failure_mode"], r["explanation"]))
    for e in guardrail_events:
        conn.execute(
            "INSERT INTO guardrail_events VALUES (?, ?, ?, ?, ?)",
            (trace["trace_id"], e["stage"], e["verdict"], e["reason"],
             e["detail"]))
    for a in correction_attempts:
        conn.execute(
            "INSERT INTO correction_attempts VALUES (?, ?, ?, ?)",
            (trace["trace_id"], a["attempt_no"], a["flagged_claim"],
             a["outcome"]))
    conn.commit()


def ingest_findings(conn: sqlite3.Connection,
                    findings_rows: list[dict]) -> None:
    """Ingest generated findings rows (see voice_ops/findings.py)."""
    for f in findings_rows:
        conn.execute(
            "INSERT INTO findings VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f["finding_id"], f["failure_mode"], f["pattern"],
             f["occurrence_count"],
             json.dumps(f["example_trace_ids"]),
             f["proposed_primitive"], f["disposition"]))
    conn.commit()


def run_query_file(conn: sqlite3.Connection, sql_text: str) -> list[tuple]:
    """Run one canned query file (a single SELECT) and return rows."""
    cur = conn.execute(sql_text.strip().rstrip(";"))
    return [tuple(row) for row in cur.fetchall()]
