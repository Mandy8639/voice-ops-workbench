"""Telemetry for the reliability deployment scenario.

Every ClaimGuide interaction produces a trace of OpenInference-style
spans with deterministic IDs (a seeded counter, never a UUID) and
seeded duration attributes. No wall-clock values are recorded inside
scored artifacts: durations are fixed per span type and labeled as
seeded attributes, so a re-run of the same traffic produces
byte-identical traces.

Span taxonomy (full workflow, Phases 3-6): ``guardrail_pre``,
``retrieval``, ``llm_call``, ``guardrail_post``,
``correction_attempt``, ``eval``. The workflow
(``reliability_workflow``) emits the operational spans; this module
assigns IDs/durations and appends one ``eval`` span per continuous
eval for eval-scored interactions.

A bare ClaimGuide record (no workflow spans — the unit-test path)
is synthesized into the same taxonomy with allow-verdict guardrail
spans, so span-completeness has one meaning across the repo.
"""

from __future__ import annotations

EVAL_SPAN_NAMES = ["groundedness", "completeness", "topic_adherence",
                   "goal_accuracy"]

# Seeded durations (ms) per span type — attributes, not measurements.
DURATIONS_MS = {"retrieval": 12, "llm_call": 40, "eval": 5,
                "guardrail_pre": 3, "guardrail_post": 4,
                "correction_attempt": 6}

# The span-completeness contract for a workflow interaction trace
# with no correction attempts (the A17 clean-set shape).
REQUIRED_SPANS = {"guardrail_pre": 1, "retrieval": 1, "llm_call": 1,
                  "guardrail_post": 1, "eval": 4}


def _synthesized_spans(record: dict) -> list[dict]:
    """Operational spans for a bare agent record (no workflow)."""
    return [
        {"span_type": "guardrail_pre", "name": "guardrail.pre_screen",
         "attributes": {"verdict": "allow", "reason": "allow",
                        "input.value": record["question"]}},
        {"span_type": "retrieval", "name": "kb_retrieval",
         "attributes": {
             "retrieval.doc_ids": [d["doc_id"]
                                   for d in record["retrieved_docs"]],
             "retrieval.sections": [d["section"]
                                    for d in record["retrieved_docs"]],
             "input.value": record["question"]}},
        {"span_type": "llm_call", "name": "claimguide_answer",
         "attributes": {
             "llm.model_name": "claimguide-deterministic",
             "input.value": record["question"],
             "output.value": " ".join(c["text"]
                                      for c in record["claims"])}},
        {"span_type": "guardrail_post", "name": "guardrail.post_screen",
         "attributes": {"verdict": "allow", "failure_mode": None}},
    ]


def build_trace(record: dict, seq: int) -> dict:
    """Build the trace for one interaction record.

    ``seq`` is the caller's deterministic sequence number; trace and
    span IDs derive from it alone. Workflow records carry their own
    ``spans``; bare agent records get the synthesized taxonomy."""
    trace_id = f"trc-{seq:04d}"
    raw_spans = record.get("spans") or _synthesized_spans(record)
    spans = []
    for raw in raw_spans:
        spans.append({
            "span_id": f"{trace_id}-s{len(spans) + 1}",
            "trace_id": trace_id,
            "span_type": raw["span_type"],
            "name": raw["name"],
            "attributes": {**raw["attributes"],
                           "duration_ms": DURATIONS_MS[raw["span_type"]]},
            "status": "ok",
        })
    # Eval spans: workflow records carry eval_rows when eval-scored;
    # bare agent records (the unit-test path) are always scored.
    if record.get("eval_rows") or "spans" not in record:
        for eval_name in EVAL_SPAN_NAMES:
            spans.append({
                "span_id": f"{trace_id}-s{len(spans) + 1}",
                "trace_id": trace_id,
                "span_type": "eval",
                "name": f"eval.{eval_name}",
                "attributes": {"eval_name": eval_name,
                               "duration_ms": DURATIONS_MS["eval"]},
                "status": "ok",
            })

    return {
        "trace_id": trace_id,
        "interaction_id": record["interaction_id"],
        "agent_config": record["agent_config"],
        "intent": record["intent"],
        "outcome": record["outcome"],
        "spans": spans,
        "retrieved_docs": record["retrieved_docs"],
    }


def span_completeness(trace: dict) -> dict:
    """Count spans by type; a trace is span-complete when it carries
    exactly the REQUIRED_SPANS taxonomy."""
    counts: dict[str, int] = {}
    for s in trace["spans"]:
        counts[s["span_type"]] = counts.get(s["span_type"], 0) + 1
    return counts


def is_span_complete(trace: dict) -> bool:
    return span_completeness(trace) == REQUIRED_SPANS
