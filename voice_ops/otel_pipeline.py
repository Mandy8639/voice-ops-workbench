"""OpenTelemetry telemetry pipeline for the Honeycomb scenario.

A small synthetic service fleet (checkout-api, inventory, payments,
notifications) is instrumented with the real OpenTelemetry SDK:
spans are created through a TracerProvider with semantic-convention
attributes and exported to plain dicts. IDs and timestamps come from
seeded generators, never from randomness or the wall clock, so the
frozen dataset regenerates byte-identically.

On top of the raw spans sits a collector-style pipeline, configured
the way a collector config is shaped (receivers -> processors ->
exporters) but implemented in-process:

  - attribute governance: an allowlist, a drop list for sensitive
    and high-cardinality keys, and a rename map for legacy keys
    (this is a cardinality/safety guard, in the spirit of the
    collector's transform/attributes processors);
  - tail-based sampling: keep every trace that contains an error
    span, keep every trace carrying an eval case id, and keep a
    deterministic baseline percentage of the rest, decided by a
    hash of the trace id (the core idea behind Honeycomb Refinery,
    implemented here at pipeline level - this is NOT Refinery);
  - wide events: one flattened row per root span, the shape
    Honeycomb-style debugging queries run against.

SLOs (availability and latency) are computed over ALL wide events
before sampling, because a sampled stream would bias them.

Diagnosis reuses the workbench's trace-to-defect idea on real OTel
spans: walk the error spans, compare the trace's config version
against the fleet baseline, and classify the defect layer -
database, cache, queue_backlog, config_deploy, downstream_service,
or healthy - citing the decisive span as evidence.

Honest scope: the services are synthetic, the collector is an
in-process implementation of a collector-shaped config (no otelcol
binary is run), and no Honeycomb account or API is used anywhere.
"""

from __future__ import annotations

import hashlib

from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import IdGenerator, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind, Status, StatusCode, set_span_in_context

BASELINE_CONFIG_VERSION = "cfg-2026.12.04-stable"
ENVIRONMENT = "production"
SERVICES = ["checkout-api", "inventory", "payments", "notifications"]

# Seeded clock: 2026-12-11T15:00:00Z in epoch nanoseconds. Trace i
# starts BASE_NS + i * 60 seconds; step offsets are inside the trace.
BASE_NS = 1_765_472_400_000_000_000
TRACE_STRIDE_NS = 60_000_000_000

KIND_MAP = {"SERVER": SpanKind.SERVER, "CLIENT": SpanKind.CLIENT,
            "INTERNAL": SpanKind.INTERNAL, "PRODUCER": SpanKind.PRODUCER,
            "CONSUMER": SpanKind.CONSUMER}

# ---------------------------------------------------------------------
# Instrumentation: real OTel SDK spans from a compact step spec.
# ---------------------------------------------------------------------


class SeededIdGenerator(IdGenerator):
    """Deterministic trace/span IDs derived from a sequence number."""

    def __init__(self, trace_seq: int) -> None:
        self._trace_id = 0x10000000000000000000000000000000 + trace_seq + 1
        self._span_counter = 0

    def generate_trace_id(self) -> int:
        return self._trace_id

    def generate_span_id(self) -> int:
        self._span_counter += 1
        return self._span_counter


def _span_dict(readable, service: str) -> dict:
    ctx = readable.context
    attrs = dict(readable.attributes or {})
    return {
        "trace_id": format(ctx.trace_id, "032x"),
        "span_id": format(ctx.span_id, "016x"),
        "parent_span_id": (format(readable.parent.span_id, "016x")
                           if readable.parent else None),
        "service": service,
        "name": readable.name,
        "kind": readable.kind.name if readable.kind else "INTERNAL",
        "status": readable.status.status_code.name,
        "start_ns": readable.start_time,
        "end_ns": readable.end_time,
        "duration_ms": round((readable.end_time - readable.start_time) / 1e6, 3),
        "attributes": attrs,
        "events": [{"name": e.name, "attributes": dict(e.attributes or {})}
                   for e in (readable.events or [])],
    }


def emit_trace(spec: dict, trace_seq: int) -> dict:
    """Run one spec through the OTel SDK and return the trace dict.

    spec: {"case_id": str|None, "steps": [step, ...]} where a step is
    {"key", "service", "name", "kind", "parent" (key|None),
     "offset_ms", "duration_ms", "attributes", "status",
     "events": [{"name", "attributes"}]}.
    Steps must be listed parents-first.
    """
    providers: dict[str, TracerProvider] = {}
    exporters: dict[str, InMemorySpanExporter] = {}
    # One shared ID generator per trace: span IDs must be unique
    # across the whole trace, not per service.
    id_generator = SeededIdGenerator(trace_seq)
    for service in SERVICES:
        exporter = InMemorySpanExporter()
        provider = TracerProvider(
            resource=Resource.create({"service.name": service}),
            id_generator=id_generator,
        )
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        providers[service] = provider
        exporters[service] = exporter

    base = BASE_NS + trace_seq * TRACE_STRIDE_NS
    spans_by_key: dict[str, object] = {}
    started: list[tuple[object, int]] = []
    for step in spec["steps"]:
        tracer = providers[step["service"]].get_tracer("fleet")
        context = None
        if step.get("parent") is not None:
            context = set_span_in_context(spans_by_key[step["parent"]])
        start_ns = base + int(step["offset_ms"] * 1e6)
        end_ns = start_ns + int(step["duration_ms"] * 1e6)
        span = tracer.start_span(
            step["name"],
            context=context if context is not None else Context(),
            kind=KIND_MAP[step["kind"]],
            attributes=dict(step.get("attributes") or {}),
            start_time=start_ns,
        )
        for event in step.get("events") or []:
            span.add_event(event["name"],
                           attributes=dict(event.get("attributes") or {}),
                           timestamp=start_ns + 1_000_000)
        if step.get("status") == "ERROR":
            span.set_status(Status(StatusCode.ERROR,
                                   step.get("status_description", "error")))
        spans_by_key[step["key"]] = span
        started.append((span, end_ns))
    for span, end_ns in reversed(started):
        span.end(end_time=end_ns)

    out_spans: list[dict] = []
    for service in SERVICES:
        providers[service].force_flush()
        for readable in exporters[service].get_finished_spans():
            out_spans.append(_span_dict(readable, service))
        providers[service].shutdown()
    out_spans.sort(key=lambda s: (s["start_ns"], s["span_id"]))
    return {"trace_id": out_spans[0]["trace_id"],
            "case_id": spec.get("case_id"),
            "spans": out_spans}


# ---------------------------------------------------------------------
# Collector-style pipeline: governance -> tail sampling -> wide events
# ---------------------------------------------------------------------

# Every attribute key the fleet is allowed to emit. Anything else is
# dropped by governance and counted as a violation.
ALLOWLIST = {
    "http.request.method", "http.route", "http.response.status_code",
    "db.system", "db.operation.name", "db.namespace",
    "messaging.system", "messaging.operation.name",
    "messaging.destination.name", "messaging.time_in_queue_ms",
    "deployment.environment", "deployment.config.version",
    "cache.hit", "eval.case_id", "error.type",
}

# Dropped on sight, with the reason recorded: credentials must never
# reach a telemetry backend, and per-user ids are unbounded
# cardinality. (A real deployment would hash or drop these at the
# SDK/collector edge; here the drop is the pipeline's job so the
# violation count is visible.)
DROP_KEYS = {
    "http.request.header.authorization": "sensitive",
    "enduser.id": "high_cardinality",
}

# Legacy keys renamed to their current semantic-convention names.
RENAME_KEYS = {"db.operation": "db.operation.name"}

GOVERNANCE_CONFIG = {"allowlist": sorted(ALLOWLIST),
                     "drop": DROP_KEYS, "rename": RENAME_KEYS}

SAMPLER_CONFIG = {"baseline_pct": 10, "keep_error_traces": True,
                  "keep_case_traces": True}


def apply_governance(trace: dict, config: dict = GOVERNANCE_CONFIG) -> tuple[dict, list[dict]]:
    """Return (governed trace, violations). The input is not mutated."""
    violations: list[dict] = []
    new_spans = []
    for span in trace["spans"]:
        attrs = dict(span["attributes"])
        for old, new in config["rename"].items():
            if old in attrs:
                attrs[new] = attrs.pop(old)
        for key in sorted(attrs):
            if key in config["drop"]:
                violations.append({"span_id": span["span_id"], "key": key,
                                   "action": "dropped",
                                   "reason": config["drop"][key]})
                del attrs[key]
            elif key not in config["allowlist"]:
                violations.append({"span_id": span["span_id"], "key": key,
                                   "action": "dropped",
                                   "reason": "not_allowlisted"})
                del attrs[key]
        new_spans.append({**span, "attributes": attrs})
    return {**trace, "spans": new_spans}, violations


def trace_has_error(trace: dict) -> bool:
    return any(s["status"] == "ERROR" for s in trace["spans"])


def tail_sample(traces: list[dict], config: dict = SAMPLER_CONFIG) -> tuple[list[dict], list[dict]]:
    """Tail-based sampling. Decisions are deterministic: the baseline
    decision hashes the trace id, so a re-run keeps the same traces."""
    kept: list[dict] = []
    decisions: list[dict] = []
    for trace in traces:
        if config["keep_error_traces"] and trace_has_error(trace):
            reason = "error"
        elif config["keep_case_traces"] and trace.get("case_id"):
            reason = "case"
        else:
            digest = hashlib.sha256(trace["trace_id"].encode()).hexdigest()
            if int(digest[:8], 16) % 100 < config["baseline_pct"]:
                reason = "baseline_hash"
            else:
                reason = "dropped"
        decisions.append({"trace_id": trace["trace_id"],
                          "case_id": trace.get("case_id"),
                          "decision": "kept" if reason != "dropped" else "dropped",
                          "reason": reason})
        if reason != "dropped":
            kept.append(trace)
    return kept, decisions


def wide_events(traces: list[dict]) -> list[dict]:
    """One flattened row per root span - the Honeycomb-style wide
    event a debugging query runs against."""
    events = []
    for trace in traces:
        root = next(s for s in trace["spans"] if s["parent_span_id"] is None)
        attrs = root["attributes"]
        events.append({
            "trace_id": trace["trace_id"],
            "case_id": trace.get("case_id"),
            "service": root["service"],
            "route": attrs.get("http.route"),
            "status_code": attrs.get("http.response.status_code"),
            "duration_ms": root["duration_ms"],
            "status": root["status"],
            "span_count": len(trace["spans"]),
            "error_span_count": sum(1 for s in trace["spans"]
                                    if s["status"] == "ERROR"),
            "services": sorted({s["service"] for s in trace["spans"]}),
            "config_version": attrs.get("deployment.config.version"),
        })
    return events


# ---------------------------------------------------------------------
# SLOs over the full (pre-sampling) wide-event stream
# ---------------------------------------------------------------------

SLO_DEFS = [
    {"name": "checkout availability", "type": "availability",
     "target": 0.99},
    {"name": "checkout latency under 1000 ms", "type": "latency",
     "target": 0.95, "threshold_ms": 1000},
]


def compute_slos(events: list[dict], defs: list[dict] = SLO_DEFS) -> list[dict]:
    out = []
    total = len(events)
    for d in defs:
        if d["type"] == "availability":
            bad = sum(1 for e in events
                      if e["status"] == "ERROR" or (e["status_code"] or 0) >= 500)
        else:
            bad = sum(1 for e in events if e["duration_ms"] > d["threshold_ms"])
        good = total - bad
        budget_total = round((1 - d["target"]) * total, 2)
        out.append({**d, "total": total, "good": good, "bad": bad,
                    "attainment": round(good / total, 4) if total else 0.0,
                    "budget_total": budget_total,
                    "budget_consumed": bad,
                    "budget_remaining": round(budget_total - bad, 2),
                    "budget_exhausted": bad > budget_total})
    return out


# ---------------------------------------------------------------------
# Completeness: does every span carry its contract attributes?
# ---------------------------------------------------------------------


def span_missing_attrs(span: dict) -> list[str]:
    attrs = span["attributes"]
    missing = []
    if not span["service"]:
        missing.append("service.name")
    if "deployment.environment" not in attrs:
        missing.append("deployment.environment")
    if "http.request.method" in attrs or span["kind"] in ("SERVER", "CLIENT"):
        for key in ("http.request.method", "http.route",
                    "http.response.status_code"):
            if key not in attrs:
                missing.append(key)
    if "db.system" in attrs:
        for key in ("db.system", "db.operation.name"):
            if key not in attrs:
                missing.append(key)
    if "messaging.system" in attrs:
        for key in ("messaging.system", "messaging.operation.name"):
            if key not in attrs:
                missing.append(key)
    return missing


def dataset_completeness(traces: list[dict]) -> dict:
    total = 0
    complete = 0
    gaps: list[dict] = []
    for trace in traces:
        for span in trace["spans"]:
            total += 1
            missing = span_missing_attrs(span)
            if missing:
                gaps.append({"trace_id": trace["trace_id"],
                             "span_id": span["span_id"], "missing": missing})
            else:
                complete += 1
    return {"spans_total": total, "spans_complete": complete,
            "rate": round(complete / total, 4) if total else 0.0,
            "gaps": gaps}


# ---------------------------------------------------------------------
# Diagnosis over real OTel spans
# ---------------------------------------------------------------------

CACHE_SYSTEMS = {"redis", "memcached"}
QUEUE_WAIT_THRESHOLD_MS = 2000


def _evidence(span: dict, keys: list[str]) -> dict:
    return {"span_id": span["span_id"], "span_name": span["name"],
            "service": span["service"],
            "attributes": {k: span["attributes"][k] for k in keys
                           if k in span["attributes"]}}


def diagnose_otel_trace(trace: dict) -> dict:
    """Classify the defect layer of one trace from its spans alone.

    Rule order is deliberate: a fleet-wide config fault masquerades
    as downstream errors, a cache failure looks like a database
    problem (redis is a db.system), and a queue backlog presents as
    latency - so config, cache, and queue are checked before the
    database and downstream rules.
    """
    spans = trace["spans"]
    root = next(s for s in spans if s["parent_span_id"] is None)
    errors = [s for s in spans if s["status"] == "ERROR"]

    def result(layer: str, span: dict | None, keys: list[str], reason: str) -> dict:
        return {"layer": layer,
                "evidence": _evidence(span, keys) if span else None,
                "reason": reason, "error_span_count": len(errors)}

    # Queue backlog: a consumer span that waited far too long, with
    # or without an error - the wait IS the incident.
    for s in spans:
        wait = s["attributes"].get("messaging.time_in_queue_ms")
        if wait is not None and wait >= QUEUE_WAIT_THRESHOLD_MS:
            return result("queue_backlog", s,
                          ["messaging.system", "messaging.time_in_queue_ms"],
                          f"consumer waited {wait} ms in queue")

    if not errors:
        return result("healthy", root, ["http.response.status_code"],
                      "no error spans and no queue backlog signal")

    # Config deploy: errors in two or more services whose spans
    # report a config version other than the fleet baseline.
    versions = {s["attributes"].get("deployment.config.version")
                for s in spans} - {None}
    error_services = {s["service"] for s in errors}
    if versions and versions != {BASELINE_CONFIG_VERSION} \
            and len(error_services) >= 2:
        # Cite the first non-root error span: the root is the victim
        # surface every fault propagates to, so the evidence for a
        # config fault is the blast radius downstream of it.
        span = next((s for s in errors if s["parent_span_id"] is not None),
                    errors[0])
        return result("config_deploy", span, ["deployment.config.version"],
                      f"errors in {len(error_services)} services on config "
                      f"version {sorted(versions)[0]} (baseline "
                      f"{BASELINE_CONFIG_VERSION})")

    # Cache: an error span against a cache system.
    for s in errors:
        if s["attributes"].get("db.system") in CACHE_SYSTEMS:
            return result("cache", s, ["db.system", "error.type"],
                          "cache span errored")

    # Database: an error span against a real database, or a database
    # span consuming most of the root duration while the trace fails.
    for s in errors:
        if "db.system" in s["attributes"]:
            return result("database", s, ["db.system", "error.type"],
                          "database span errored")
    for s in spans:
        if "db.system" in s["attributes"] \
                and s["duration_ms"] >= 0.5 * root["duration_ms"]:
            return result("database", s, ["db.system"],
                          "database span dominates the trace duration")

    # Downstream: a client span that got a 5xx from a dependency.
    for s in errors:
        code = s["attributes"].get("http.response.status_code") or 0
        if s["kind"] == "CLIENT" and code >= 500:
            return result("downstream_service", s,
                          ["http.response.status_code", "http.route"],
                          f"client span received {code} from a dependency")

    span = errors[0]
    return result("downstream_service", span, ["error.type"],
                  "error spans present with no stronger layer signal")


# ---------------------------------------------------------------------
# The whole pipeline, as the eval runner and the API both call it
# ---------------------------------------------------------------------


def run_pipeline(dataset: dict) -> dict:
    raw_traces = dataset["traces"]
    governed: list[dict] = []
    violations: list[dict] = []
    for trace in raw_traces:
        g_trace, g_violations = apply_governance(trace)
        governed.append(g_trace)
        violations.extend(g_violations)

    completeness = dataset_completeness(governed)
    kept, decisions = tail_sample(governed)

    raw_error_ids = {t["trace_id"] for t in raw_traces if trace_has_error(t)}
    kept_ids = {t["trace_id"] for t in kept}
    sampling_integrity = (round(len(raw_error_ids & kept_ids) / len(raw_error_ids), 4)
                          if raw_error_ids else 1.0)

    events_all = wide_events(governed)
    slos = compute_slos(events_all)

    expectations = dataset.get("expectations") or {}
    case_rows = []
    for trace in kept:
        if not trace.get("case_id"):
            continue
        diagnosis = diagnose_otel_trace(trace)
        expected = expectations.get(trace["case_id"], {})
        case_rows.append({
            "case_id": trace["case_id"],
            "layer": diagnosis["layer"],
            "expected_layer": expected.get("layer"),
            "passed": diagnosis["layer"] == expected.get("layer"),
            "evidence_span": (diagnosis["evidence"] or {}).get("span_name"),
            "expected_evidence_span": expected.get("evidence_span"),
            "evidence_ok": (diagnosis["evidence"] or {}).get("span_name")
                           == expected.get("evidence_span"),
            "reason": diagnosis["reason"],
        })
    correct = sum(1 for r in case_rows if r["passed"])
    return {
        "traces_total": len(raw_traces),
        "traces_kept": len(kept),
        "sampling": {"config": SAMPLER_CONFIG, "decisions": decisions,
                     "kept_by_reason": {
                         r: sum(1 for d in decisions if d["reason"] == r)
                         for r in ("error", "case", "baseline_hash", "dropped")},
                     "error_traces_total": len(raw_error_ids),
                     "error_traces_kept": len(raw_error_ids & kept_ids),
                     "sampling_integrity": sampling_integrity},
        "governance": {"config": {"allowlist": GOVERNANCE_CONFIG["allowlist"],
                                  "drop": GOVERNANCE_CONFIG["drop"],
                                  "rename": GOVERNANCE_CONFIG["rename"]},
                       "violations": violations,
                       "violation_count": len(violations)},
        "completeness": completeness,
        "slos": slos,
        "cases": case_rows,
        "diagnosis_accuracy": (round(correct / len(case_rows), 4)
                               if case_rows else 0.0),
        "diagnosis_correct": correct,
        "diagnosis_total": len(case_rows),
        "wide_events_sample": events_all[:12],
    }
