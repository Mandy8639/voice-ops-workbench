"""Telemetry for the reliability deployment scenario.

Every ClaimGuide interaction produces a trace of OpenInference-style
spans — ``retrieval``, ``llm_call``, and one ``eval`` span per
continuous eval — with deterministic IDs (a seeded counter, never a
UUID) and seeded duration attributes. No wall-clock values are
recorded inside scored artifacts: durations are fixed per span type
and labeled as seeded attributes, so a re-run of the same traffic
produces byte-identical traces.

Span taxonomy in Phases 0-2: ``retrieval``, ``llm_call``, ``eval``.
Guardrail and correction spans join the taxonomy in Phase 3, when
the workflow that emits them exists.
"""

from __future__ import annotations

EVAL_SPAN_NAMES = ["groundedness", "completeness", "topic_adherence",
                   "goal_accuracy"]

# Seeded durations (ms) per span type — attributes, not measurements.
DURATIONS_MS = {"retrieval": 12, "llm_call": 40, "eval": 5}

# The span-completeness contract for a Phase 0-2 interaction trace.
REQUIRED_SPANS = {"retrieval": 1, "llm_call": 1, "eval": 4}


def build_trace(record: dict, seq: int) -> dict:
    """Build the trace for one scored interaction record.

    ``seq`` is the caller's deterministic sequence number; trace and
    span IDs derive from it alone."""
    trace_id = f"trc-{seq:04d}"
    spans = []

    def add(span_type: str, name: str, attributes: dict) -> None:
        attrs = dict(attributes)
        attrs["duration_ms"] = DURATIONS_MS[span_type]
        spans.append({
            "span_id": f"{trace_id}-s{len(spans) + 1}",
            "trace_id": trace_id,
            "span_type": span_type,
            "name": name,
            "attributes": attrs,
            "status": "ok",
        })

    add("retrieval", "kb_retrieval", {
        "retrieval.doc_ids": [d["doc_id"] for d in record["retrieved_docs"]],
        "retrieval.sections": [d["section"]
                                for d in record["retrieved_docs"]],
        "input.value": record["question"],
    })
    add("llm_call", "claimguide_answer", {
        "llm.model_name": "claimguide-deterministic",
        "input.value": record["question"],
        "output.value": " ".join(c["text"] for c in record["claims"]),
    })
    for eval_name in EVAL_SPAN_NAMES:
        add("eval", f"eval.{eval_name}", {"eval_name": eval_name})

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
