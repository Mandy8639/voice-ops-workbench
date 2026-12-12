"""Generate the frozen OpenTelemetry incident-replay dataset.

Sixteen hand-designed cases (4 healthy controls, 12 incidents across
five defect layers) plus 84 healthy background traces - a 100-trace
window. Every trace is produced by the real OpenTelemetry SDK via
voice_ops.otel_pipeline.emit_trace with seeded IDs and a seeded
clock, so regeneration is byte-identical.

The EXPECTED dict below is HAND-WRITTEN from the case designs: the
defect layer each case was built to exhibit and the span that proves
it. It is authored independently of the diagnosis implementation in
otel_pipeline.py, which reads only span data. If the eval ever
disagrees with an expectation, the disagreement is a finding about
the rules or the case design - never a reason to edit the
expectation to match the output.

The fleet leaks two attributes on every root span on purpose
(http.request.header.authorization and enduser.id): governance in
the pipeline is expected to drop both, and the eval counts the
drops. The inventory database span uses the legacy db.operation key
on purpose: governance renames it to db.operation.name.

Run: .venv/bin/python eval/generate_otel_dataset.py
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

from voice_ops.otel_pipeline import BASELINE_CONFIG_VERSION, emit_trace  # noqa: E402

HERE = pathlib.Path(__file__).parent
BAD_CONFIG = "cfg-2026.12.11-bad"


def step(key, service, name, kind, parent, offset, duration, attrs,
         status="OK", events=None):
    return {"key": key, "service": service, "name": name, "kind": kind,
            "parent": parent, "offset_ms": offset, "duration_ms": duration,
            "attributes": attrs, "status": status, "events": events or []}


def base_attrs(config_version):
    return {"deployment.environment": "production",
            "deployment.config.version": config_version}


def http_attrs(method, route, code, config_version):
    return {**base_attrs(config_version), "http.request.method": method,
            "http.route": route, "http.response.status_code": code}


def checkout_steps(*, root_duration=620, root_code=200, config_version=BASELINE_CONFIG_VERSION,
                   case_id=None, inv_code=200, inv_db_ms=45, inv_db_error=None,
                   include_inv_db=True, pay_code=200, pay_db_ms=60,
                   pay_db_error=None, pay_db_count=1, cache="hit",
                   cache_error=None, queue_wait_ms=250, consumer_error=None,
                   email_code=200, omit_pay_server=False, omit_email=False):
    """One checkout request across the fleet, with defect knobs.

    Span tree: root(checkout-api) -> inventory client/server/db,
    payments client/server/cache/db, notifications producer/consumer
    -> email client.
    """
    root_status = "ERROR" if root_code >= 500 else "OK"
    root_attrs = http_attrs("POST", "/checkout", root_code, config_version)
    # The fleet's two known leaks ride every root span (see docstring).
    root_attrs["http.request.header.authorization"] = "Bearer seeded-token"
    root_attrs["enduser.id"] = "user-0042"
    if case_id:
        root_attrs["eval.case_id"] = case_id
    steps = [step("root", "checkout-api", "POST /checkout", "SERVER", None,
                  0, root_duration, root_attrs, root_status)]

    inv_status = "ERROR" if inv_code >= 500 else "OK"
    steps.append(step("inv_client", "checkout-api", "POST /reserve", "CLIENT",
                      "root", 10, 190,
                      http_attrs("POST", "/reserve", inv_code, config_version),
                      inv_status))
    steps.append(step("inv_server", "inventory", "POST /reserve", "SERVER",
                      "inv_client", 20, 170,
                      http_attrs("POST", "/reserve", inv_code, config_version),
                      inv_status))
    if include_inv_db:
        db_attrs = {**base_attrs(config_version), "db.system": "postgresql",
                    "db.operation": "SELECT", "db.namespace": "inventory"}
        events = []
        if inv_db_error:
            db_attrs["error.type"] = inv_db_error
            events = [{"name": "exception",
                       "attributes": {"exception.type": inv_db_error}}]
        steps.append(step("inv_db", "inventory", "SELECT stock", "INTERNAL",
                          "inv_server", 40, inv_db_ms, db_attrs,
                          "ERROR" if inv_db_error else "OK", events))

    pay_status = "ERROR" if pay_code >= 500 else "OK"
    steps.append(step("pay_client", "checkout-api", "POST /charge", "CLIENT",
                      "root", 300, 320,
                      http_attrs("POST", "/charge", pay_code, config_version),
                      pay_status))
    if not omit_pay_server:
        steps.append(step("pay_server", "payments", "POST /charge", "SERVER",
                          "pay_client", 310, 300,
                          http_attrs("POST", "/charge", pay_code, config_version),
                          pay_status))
        if cache != "absent":
            cache_attrs = {**base_attrs(config_version), "db.system": "redis",
                           "db.operation.name": "GET",
                           "cache.hit": cache == "hit"}
            events = []
            if cache_error:
                cache_attrs["error.type"] = cache_error
                events = [{"name": "exception",
                           "attributes": {"exception.type": cache_error}}]
            steps.append(step("pay_cache", "payments", "GET session-token",
                              "INTERNAL", "pay_server", 320, 25, cache_attrs,
                              "ERROR" if cache_error else "OK", events))
        for i in range(pay_db_count):
            db_attrs = {**base_attrs(config_version),
                        "db.system": "postgresql",
                        "db.operation.name": "INSERT",
                        "db.namespace": "billing"}
            events = []
            err = pay_db_error if i == 0 else None
            if err:
                db_attrs["error.type"] = err
                events = [{"name": "exception",
                           "attributes": {"exception.type": err}}]
            steps.append(step(f"pay_db_{i}", "payments", "INSERT charges",
                              "INTERNAL", "pay_server", 350 + i * 30,
                              pay_db_ms, db_attrs,
                              "ERROR" if err else "OK", events))

    steps.append(step("msg_producer", "checkout-api", "notifications.publish",
                      "PRODUCER", "root", root_duration - 120, 15,
                      {**base_attrs(config_version),
                       "messaging.system": "kafka",
                       "messaging.operation.name": "publish",
                       "messaging.destination.name": "notifications"}))
    consumer_offset = root_duration - 105 + queue_wait_ms
    consumer_attrs = {**base_attrs(config_version),
                      "messaging.system": "kafka",
                      "messaging.operation.name": "process",
                      "messaging.destination.name": "notifications",
                      "messaging.time_in_queue_ms": queue_wait_ms}
    if consumer_error:
        consumer_attrs["error.type"] = consumer_error
    steps.append(step("msg_consumer", "notifications", "notifications.process",
                      "CONSUMER", "msg_producer", consumer_offset, 180,
                      consumer_attrs, "ERROR" if consumer_error else "OK"))
    if not omit_email:
        email_status = "ERROR" if email_code >= 500 else "OK"
        steps.append(step("email_client", "notifications", "POST /send",
                          "CLIENT", "msg_consumer", consumer_offset + 20, 120,
                          http_attrs("POST", "/send", email_code, config_version),
                          email_status))
    return steps


# ---------------------------------------------------------------------
# The 16 cases. Knobs express the DESIGN; EXPECTED is hand-written
# from the same design intent, independently of the diagnosis code.
# ---------------------------------------------------------------------

CASE_SPECS: dict[str, dict] = {
    "H-01": {},
    "H-02": {"cache": "miss", "root_duration": 540},
    "H-03": {"root_duration": 940, "inv_db_ms": 300, "pay_db_ms": 240},
    "H-04": {"root_duration": 480, "queue_wait_ms": 300},
    "DB-01": {"pay_db_error": "db.timeout", "pay_db_ms": 2400,
              "pay_code": 500, "root_code": 500, "root_duration": 2900},
    "DB-02": {"inv_db_error": "db.deadlock", "inv_db_ms": 900,
              "inv_code": 500, "root_code": 500, "root_duration": 1500},
    "DB-03": {"pay_db_error": "db.connection_pool_exhausted",
              "pay_db_ms": 1800, "pay_code": 500, "root_code": 500,
              "root_duration": 2100},
    "DS-01": {"inv_code": 503, "root_code": 503, "root_duration": 800,
              "include_inv_db": False},
    "DS-02": {"pay_code": 504, "root_code": 504, "root_duration": 2000,
              "omit_pay_server": True},
    "DS-03": {"email_code": 502},
    "CFG-01": {"config_version": BAD_CONFIG, "inv_code": 500,
               "pay_code": 500, "root_code": 500, "root_duration": 900},
    "CFG-02": {"config_version": BAD_CONFIG, "pay_code": 500,
               "email_code": 502, "consumer_error": "consumer.config_error",
               "root_code": 500, "root_duration": 1100},
    "Q-01": {"queue_wait_ms": 8500, "root_duration": 700},
    "Q-02": {"queue_wait_ms": 6200, "root_duration": 720,
             "consumer_error": "consumer.timeout"},
    "C-01": {"cache_error": "cache.connection_refused", "pay_db_count": 3,
             "pay_db_ms": 300, "pay_code": 500, "root_code": 500,
             "root_duration": 1800},
    "C-02": {"cache_error": "cache.timeout", "cache": "miss",
             "pay_db_count": 4, "pay_db_ms": 260, "root_duration": 1600},
}

EXPECTED: dict[str, dict] = {
    "H-01": {"layer": "healthy", "evidence_span": "POST /checkout"},
    "H-02": {"layer": "healthy", "evidence_span": "POST /checkout"},
    "H-03": {"layer": "healthy", "evidence_span": "POST /checkout"},
    "H-04": {"layer": "healthy", "evidence_span": "POST /checkout"},
    "DB-01": {"layer": "database", "evidence_span": "INSERT charges"},
    "DB-02": {"layer": "database", "evidence_span": "SELECT stock"},
    "DB-03": {"layer": "database", "evidence_span": "INSERT charges"},
    "DS-01": {"layer": "downstream_service", "evidence_span": "POST /reserve"},
    "DS-02": {"layer": "downstream_service", "evidence_span": "POST /charge"},
    "DS-03": {"layer": "downstream_service", "evidence_span": "POST /send"},
    "CFG-01": {"layer": "config_deploy", "evidence_span": "POST /reserve"},
    "CFG-02": {"layer": "config_deploy", "evidence_span": "POST /charge"},
    "Q-01": {"layer": "queue_backlog", "evidence_span": "notifications.process"},
    "Q-02": {"layer": "queue_backlog", "evidence_span": "notifications.process"},
    "C-01": {"layer": "cache", "evidence_span": "GET session-token"},
    "C-02": {"layer": "cache", "evidence_span": "GET session-token"},
}


def background_spec(i: int) -> dict:
    """Deterministic healthy background traffic (no case id)."""
    duration = 300 + ((i * 37) % 500)
    if i % 17 == 0:
        duration = 1050  # a few slow-but-successful requests
    return {"case_id": None,
            "steps": checkout_steps(root_duration=duration,
                                    queue_wait_ms=100 + (i * 13) % 300,
                                    cache="hit" if i % 3 else "miss")}


def main() -> None:
    traces = []
    seq = 0
    for case_id, knobs in CASE_SPECS.items():
        spec = {"case_id": case_id,
                "steps": checkout_steps(case_id=case_id, **knobs)}
        traces.append(emit_trace(spec, seq))
        seq += 1
    for i in range(84):
        traces.append(emit_trace(background_spec(i), seq))
        seq += 1

    dataset = {
        "scenario": {
            "name": "honeycomb-otel-incident-replay",
            "description": (
                "A 100-trace window from a synthetic four-service fleet "
                "instrumented with the OpenTelemetry SDK: 16 hand-designed "
                "incident-replay cases (4 healthy controls, 12 incidents "
                "across five defect layers) plus 84 healthy background "
                "traces. Expectations are hand-written in the generator, "
                "independently of the diagnosis rules."),
            "services": ["checkout-api", "inventory", "payments",
                         "notifications"],
            "baseline_config_version": BASELINE_CONFIG_VERSION,
        },
        "traces": traces,
        "expectations": EXPECTED,
    }
    raw = json.dumps(dataset, indent=1).encode()
    (HERE / "otel_dataset.json").write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    (HERE / "otel_dataset.sha256").write_text(digest + "\n")
    print(f"wrote otel_dataset.json: {len(traces)} traces, "
          f"{sum(len(t['spans']) for t in traces)} spans, sha256 {digest}")


if __name__ == "__main__":
    main()
