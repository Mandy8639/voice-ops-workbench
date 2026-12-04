"""Call traces and the root-cause diagnosis engine.

Every simulated call emits a trace: an ordered list of spans
(asr -> qualification -> policy_check -> slot_check -> gate_check ->
tool_call -> crm_response -> outcome), each with its payload. This is
the workbench's centerpiece: given a bad call, walk the trace backward
and name the defect layer, citing the span that proves it — the Hatch
JD's workflow, verbatim in spirit: "start from one bad call and work
backward through agent spans, tool-call arguments, application logs."

Defect layers: asr_transcript, prompt_policy, tool_schema, crm_api,
slot_logic.
"""

from __future__ import annotations

LAYERS = ["asr_transcript", "prompt_policy", "tool_schema", "crm_api", "slot_logic"]


def span(name: str, status: str, payload: dict | None = None) -> dict:
    return {"name": name, "status": status, "payload": payload or {}}


def diagnose(trace: dict) -> dict:
    """Classify the defect layer of a failed call trace.

    Deterministic rules, checked in signal-strength order. Returns
    {layer, root_cause, evidence_span, evidence} — layer is None for a
    healthy trace."""
    spans = trace["spans"]

    def find(name: str) -> tuple[int, dict] | tuple[None, None]:
        for i, s in enumerate(spans):
            if s["name"] == name:
                return i, s
        return None, None

    # 1. ASR: low confidence or garbled tokens poison everything after.
    i, s = find("asr")
    if s is not None and (s["payload"].get("confidence", 1.0) < 0.6
                          or s["payload"].get("garbled")):
        return {"layer": "asr_transcript", "root_cause": "low_asr_confidence",
                "evidence_span": i,
                "evidence": f"asr confidence={s['payload'].get('confidence')} "
                            f"garbled={s['payload'].get('garbled', False)}"}

    # 2. Tool schema: payload rejected by the CRM (422 / validation).
    i, s = find("crm_response")
    if s is not None and s["payload"].get("http_status", s["payload"].get("status")) == 422:
        return {"layer": "tool_schema", "root_cause": "payload_schema_rejected",
                "evidence_span": i,
                "evidence": f"crm returned 422: {s['payload'].get('error')}"}
    i, s = find("tool_call")
    if s is not None and s["payload"].get("validation_error"):
        return {"layer": "tool_schema", "root_cause": "payload_schema_rejected",
                "evidence_span": i,
                "evidence": f"tool payload validation_error={s['payload']['validation_error']}"}

    # 3. Slot logic: a stale-cache slot was trusted and the booking hit
    #    a conflict at the source of truth.
    i, s = find("slot_check")
    j, r = find("crm_response")
    if (s is not None and s["payload"].get("source") == "stale_cache"
            and r is not None and r["payload"].get("http_status", r["payload"].get("status")) == 409):
        return {"layer": "slot_logic", "root_cause": "stale_slot_conflict",
                "evidence_span": i,
                "evidence": "slot came from stale cache; crm returned 409 conflict"}

    # 4. CRM API: server error / timeout at the CRM boundary.
    _status = r["payload"].get("http_status", r["payload"].get("status", 0)) if r is not None else 0
    if r is not None and ((_status or 0) >= 500
                          or r["payload"].get("timeout")):
        return {"layer": "crm_api", "root_cause": "crm_server_error",
                "evidence_span": j,
                "evidence": f"crm status={_status} "
                            f"timeout={r['payload'].get('timeout', False)}"}

    # 5. Prompt/policy: a required qualification or policy step was
    #    skipped, so the agent acted on a policy it never checked.
    for name in ("policy_check", "qualification"):
        i, s = find(name)
        if s is not None and s["status"] == "skipped":
            return {"layer": "prompt_policy", "root_cause": "skipped_policy_step",
                    "evidence_span": i,
                    "evidence": f"{name} span status=skipped"}

    return {"layer": None, "root_cause": "none", "evidence_span": None,
            "evidence": "no defect signature found"}
