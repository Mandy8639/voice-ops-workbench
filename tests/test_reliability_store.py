"""Unit tests for telemetry + the trace store: span completeness,
deterministic IDs, DDL invariants (including the structural
correction-attempt cap), and the canned queries executing against a
seeded store."""

import pathlib
import sqlite3

import pytest

from voice_ops import telemetry
from voice_ops.eval_engine import score_interaction
from voice_ops.reliability_platform import ClaimGuide
from voice_ops.trace_store import (create_store, ingest_trace,
                                   run_query_file)

ROOT = pathlib.Path(__file__).parent.parent


def seeded_store(tmp_path):
    conn = create_store(str(tmp_path / "t.db"))
    seq = 0
    for config in ("cg_v1", "cg_v2", "cg_v2_broken"):
        seq += 1
        record = ClaimGuide(config).run({
            "interaction_id": f"ix-{config}", "intent": "deductible_question",
            "topic": "deductible", "question": "What is my deductible?",
            "goal_elements": ["deductible_amount"],
            "required_elements": []})
        trace = telemetry.build_trace(record, seq)
        ingest_trace(conn, trace, score_interaction(record))
    return conn


def test_trace_ids_and_spans_are_deterministic():
    record = ClaimGuide("cg_v2").run({
        "interaction_id": "ix-1", "intent": "rental_question",
        "topic": "rental", "question": "?",
        "goal_elements": ["rental_limit"], "required_elements": []})
    t1 = telemetry.build_trace(record, 7)
    t2 = telemetry.build_trace(record, 7)
    assert t1 == t2
    assert t1["trace_id"] == "trc-0007"
    assert telemetry.is_span_complete(t1)
    assert telemetry.span_completeness(t1) == \
        {"guardrail_pre": 1, "retrieval": 1, "llm_call": 1,
         "guardrail_post": 1, "eval": 4}


def test_store_tables_exist_and_documents_dedupe(tmp_path):
    conn = seeded_store(tmp_path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"traces", "spans", "documents", "eval_results",
            "guardrail_events", "correction_attempts",
            "findings"} <= tables
    # The same KB docs are retrieved by all three configs but stored once.
    n_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    assert n_docs == 3  # deductible 2025.2 + 2026.1 + premium
    n_traces = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
    assert n_traces == 3


def test_correction_attempt_cap_is_structural(tmp_path):
    conn = create_store(str(tmp_path / "cap.db"))
    conn.execute("INSERT INTO traces VALUES "
                 "('trc-x', 'ix-x', 'cg_v2', 'claim_status_question', "
                 "6, 'held')")
    conn.execute("INSERT INTO correction_attempts VALUES "
                 "('trc-x', 2, 'claim', 'still_failing')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO correction_attempts VALUES "
                     "('trc-x', 3, 'claim', 'still_failing')")


def test_all_canned_queries_execute(tmp_path):
    conn = seeded_store(tmp_path)
    for q in sorted((ROOT / "queries").glob("*.sql")):
        rows = run_query_file(conn, q.read_text())
        assert isinstance(rows, list), q.name
    # Q1 against this 3-trace seed: v1 and broken fail groundedness
    # (+topic for v1), v2 passes everything.
    q1 = run_query_file(
        conn, (ROOT / "queries" / "q1_eval_pass_rate_by_config.sql")
        .read_text())
    by_config = {r[0]: r for r in q1}
    assert by_config["cg_v2"][2] == 4  # passed of 4
    assert by_config["cg_v1"][2] == 2
    assert by_config["cg_v2_broken"][2] == 3
