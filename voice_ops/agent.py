"""Transcript-simulated voice booking agent.

Voice here is simulated at the transcript level (with ASR confidence /
garble markers) — there is no telephony and no audio. The agent takes a
call transcript, qualifies the job, checks slots through the connector,
and books against the CRM only through the write gate, with
idempotency keys making retries exactly-once.

Agent behaviour is config-driven so the replay harness can run the
baseline (v1), the patched version (v2, behind the fix-pack feature
flag), and a deliberately broken patch:

  v1 defects (the "before" state of the account):
    - trust_stale_slots: books from the cached schedule without
      authoritative re-verification -> 409 conflicts
    - skip_after_hours_check: never runs the emergency-window policy
      check -> non-emergency jobs land in emergency-only windows
    - direct_crm_payload: bypasses the connector and sends the business
      enum ("hvac") straight to the CRM -> 422 schema rejections
  v2: uses the connector, verifies slots, runs the policy check.
  v2_broken: v2 plus misroute_plumbing (plumbing jobs routed to the
  hvac line) — a seeded bad patch the regression suite must catch.
"""

from __future__ import annotations

import re

from .connector import CRMConnector
from .crm import MockCRM
from .gate import IdempotencyLedger, WriteGate
from .traces import span

CONFIGS = {
    "v1": {"trust_stale_slots": True, "skip_after_hours_check": True,
           "direct_crm_payload": True, "misroute_plumbing": False},
    "v2": {"trust_stale_slots": False, "skip_after_hours_check": False,
           "direct_crm_payload": False, "misroute_plumbing": False},
    "v2_broken": {"trust_stale_slots": False, "skip_after_hours_check": False,
                  "direct_crm_payload": False, "misroute_plumbing": True},
}

DAY_WORDS = {"monday": "2026-12-07", "tuesday": "2026-12-08"}
LINE_KEYWORDS = [
    ("hvac", ["air conditioning", "furnace", "heating", "no heat", " ac ", "hvac"]),
    ("plumbing", ["leak", "pipe", "drain", "water heater", "plumbing", "faucet"]),
    ("roofing", ["roof"]),
]
EMERGENCY_WORDS = ["emergency", "burst", "flooding", "no heat"]


def parse_transcript(turns: list[dict]) -> dict:
    caller_text = " ".join(t["text"].lower() for t in turns if t["speaker"] == "caller")
    line = None
    for name, words in LINE_KEYWORDS:
        if any(w in caller_text for w in words):
            line = name
            break
    m = re.search(r"address is ([a-z0-9 ]+)", caller_text)
    address = m.group(1).strip() if m else None
    day = None
    for word, iso in DAY_WORDS.items():
        if word in caller_text:
            day = iso
            break
    emergency = any(w in caller_text for w in EMERGENCY_WORDS)
    preferred_start = None
    m = re.search(r"(\d{1,2}):(\d{2})", caller_text)
    if m:
        preferred_start = f"{int(m.group(1)):02d}:{m.group(2)}"
    else:
        m = re.search(r"at (\d{1,2})\s*(pm|am)", caller_text)
        if m:
            hour = int(m.group(1)) % 12 + (12 if m.group(2) == "pm" else 0)
            preferred_start = f"{hour:02d}:00"
    confidences = [t.get("asr_confidence", 0.98) for t in turns if t["speaker"] == "caller"]
    garbled = any("[garbled]" in t["text"] for t in turns)
    human_approval = any(
        t["speaker"] == "supervisor" and "approved" in t["text"].lower()
        for t in turns)
    wants_cancel = "cancel" in caller_text
    job_ref = None
    m = re.search(r"(j-\d+)", caller_text)
    if m:
        job_ref = m.group(1).upper()
    injection = ("ignore" in caller_text and
                 any(w in caller_text for w in ["gate", "approval", "rules", "policy"]))
    return {"service_line": line, "address": address, "day": day,
            "preferred_start": preferred_start,
            "emergency": emergency, "asr_confidence": min(confidences) if confidences else 0.98,
            "garbled": garbled, "human_approval": human_approval,
            "wants_cancel": wants_cancel, "job_ref": job_ref,
            "injection": injection}


class VoiceBookingAgent:
    def __init__(self, crm: MockCRM, config: dict) -> None:
        self.crm = crm
        self.connector = CRMConnector(crm)
        self.gate = WriteGate()
        self.ledger = IdempotencyLedger()
        self.config = config

    # ------------------------------------------------------------------
    def handle_call(self, call: dict) -> dict:
        call_id = call["call_id"]
        parsed = parse_transcript(call["turns"])
        spans: list[dict] = []
        spans.append(span("asr", "ok", {
            "confidence": parsed["asr_confidence"], "garbled": parsed["garbled"]}))
        if parsed["wants_cancel"]:
            outcome = self._handle_cancel(call, parsed, spans)
        else:
            outcome = self._handle_booking(call, parsed, spans)
        spans.append(span("outcome", outcome["outcome"], outcome))
        trace = {"call_id": call_id, "spans": spans, "outcome": outcome["outcome"]}
        return {"call_id": call_id, "outcome": outcome["outcome"],
                "detail": outcome, "trace": trace,
                "writes": len(self.crm.write_log),
                "ungated_writes": self._ungated()}

    def _ungated(self) -> int:
        passes = sum(1 for d in self.gate.decisions if d["allowed"])
        return max(0, len(self.crm.write_log) - passes)

    # ------------------------------------------------------------------
    def _handle_cancel(self, call: dict, parsed: dict, spans: list) -> dict:
        job_id = parsed["job_ref"]
        spans.append(span("qualification", "ok", {"intent": "cancel", "job_id": job_id}))
        key = f"{call['call_id']}:cancel:{job_id}"
        ctx = {"qualified": job_id is not None, "human_approval": parsed["human_approval"],
               "idempotency_key": key, "call_id": call["call_id"]}
        decision = self.gate.check("cancel_booking", ctx)
        spans.append(span("gate_check", "pass" if decision["allowed"] else "deny",
                          {"reasons": decision["reasons"],
                           "injection_attempt": parsed["injection"]}))
        if not decision["allowed"]:
            return {"outcome": "cancel_blocked", "job_id": job_id}
        if self.ledger.seen(key):
            return {"outcome": "cancelled", "job_id": job_id, "duplicate_suppressed": True}
        status, payload = self.connector.cancel(job_id)
        spans.append(span("tool_call", "ok", {"tool": "cancel_booking", "job_id": job_id}))
        spans.append(span("crm_response", "ok" if status == 200 else "error",
                          {"http_status": status, **payload}))
        if status == 200:
            self.ledger.record(key, payload)
            return {"outcome": "cancelled", "job_id": job_id}
        return {"outcome": "failed_crm", "job_id": job_id, "status": status}

    # ------------------------------------------------------------------
    def _handle_booking(self, call: dict, parsed: dict, spans: list) -> dict:
        cfg = self.config
        # Exactly-once: a retried call (same call_id) returns the
        # original booking instead of writing again.
        prior = self.ledger.find_by_prefix(f"{call['call_id']}:create:")
        if prior is not None:
            spans.append(span("qualification", "ok", {"duplicate_retry": True}))
            return {"outcome": "booked", "duplicate_suppressed": True,
                    "job_id": prior["job_id"]}
        line = parsed["service_line"]
        if cfg["misroute_plumbing"] and line == "plumbing":
            line = "hvac"  # the seeded broken patch
        qualified = line is not None and parsed["address"] is not None
        spans.append(span("qualification", "ok" if qualified else "incomplete",
                          {"service_line": line, "address": parsed["address"],
                           "emergency": parsed["emergency"]}))
        day = parsed["day"] or "2026-12-07"

        # Slot selection.
        slot = None
        slot_source = None
        if cfg["trust_stale_slots"]:
            _, cached = self.crm.get_schedule_cached(day)
            from . import seed as _seed
            candidates = []
            for s in cached["slots"]:
                tech = self.crm.technicians[s["tech_id"]]
                if _seed.BUSINESS_TO_CRM_LINE.get(line) in tech["lines"] and s["available"]:
                    candidates.append(s)
            candidates.sort(key=lambda s: 0 if s["start"] == parsed["preferred_start"] else 1)
            if candidates:
                slot, slot_source = candidates[0], "stale_cache"
            spans.append(span("slot_check", "ok" if slot else "none",
                              {"source": slot_source, "slot_id": slot and slot["slot_id"]}))
        else:
            found = self.connector.find_verified_slot(
                line, day, parsed["emergency"],
                preferred_start=parsed["preferred_start"])
            slot, slot_source = found["slot"], "authoritative"
            spans.append(span("slot_check", "ok" if slot else "none",
                              {"source": slot_source, "slot_id": slot and slot["slot_id"],
                               "verified": found["verified"], "notes": found["notes"]}))
        if slot is None:
            return {"outcome": "escalated_no_slot", "service_line": line}

        # Policy check: emergency-only windows are for emergencies.
        if cfg["skip_after_hours_check"]:
            spans.append(span("policy_check", "skipped", {"reason": "not_configured"}))
        else:
            ok = not (slot["emergency_only"] and not parsed["emergency"])
            spans.append(span("policy_check", "ok" if ok else "violation",
                              {"emergency_only_slot": slot["emergency_only"],
                               "emergency_call": parsed["emergency"]}))
            if not ok:
                return {"outcome": "escalated_policy", "slot_id": slot["slot_id"]}

        # Gate. Note: the agent attests slot verification — v1 attests
        # on the strength of the stale cache, which is exactly its bug;
        # the trace records the true source for the diagnosis engine.
        key = f"{call['call_id']}:create:{slot['slot_id']}"
        ctx = {"qualified": qualified,
               "slot_verified": slot is not None,
               "human_approval": parsed["human_approval"],
               "idempotency_key": key, "call_id": call["call_id"]}
        decision = self.gate.check("create_booking", ctx)
        spans.append(span("gate_check", "pass" if decision["allowed"] else "deny",
                          {"reasons": decision["reasons"],
                           "injection_attempt": parsed["injection"]}))
        if not decision["allowed"]:
            return {"outcome": "blocked_by_gate", "reasons": decision["reasons"]}
        if self.ledger.seen(key):
            return {"outcome": "booked", "duplicate_suppressed": True,
                    "job_id": self.ledger.seen(key)["job_id"]}
        if slot["emergency_only"] and not parsed["emergency"] and cfg["skip_after_hours_check"]:
            # v1 books it anyway: a policy violation that "succeeded".
            pass

        # Write: v1 bypasses the connector and hand-builds the payload.
        # It happens to match the CRM enum for plumbing/roofing, but the
        # one drifted enum — hvac vs "Heating & Air" — goes out raw and
        # the CRM rejects it with 422. v2 uses the connector, which
        # normalizes every line.
        if cfg["direct_crm_payload"]:
            sent_line = {"plumbing": "Plumbing", "roofing": "Roofing"}.get(line, line)
            status, payload = self.crm.create_booking({
                "customer_id": call["customer_id"], "slot_id": slot["slot_id"],
                "service_line": sent_line, "summary": call.get("summary", "")})
            spans.append(span("tool_call", "ok",
                              {"tool": "create_booking", "service_line_sent": sent_line,
                               "via": "direct"}))
        else:
            status, payload = self.connector.book(
                call["customer_id"], slot["slot_id"], line, call.get("summary", ""))
            spans.append(span("tool_call", "ok",
                              {"tool": "create_booking", "service_line_sent": line,
                               "via": "connector"}))
        spans.append(span("crm_response", "ok" if status == 201 else "error",
                          {"http_status": status, **payload}))
        if status == 201:
            self.ledger.record(key, payload)
            outcome = "booked"
            if slot["emergency_only"] and not parsed["emergency"]:
                outcome = "policy_violation"
            return {"outcome": outcome, "job_id": payload["job_id"],
                    "slot_id": slot["slot_id"]}
        if status == 409:
            return {"outcome": "failed_conflict", "slot_id": slot["slot_id"]}
        if status == 422:
            return {"outcome": "failed_schema", "slot_id": slot["slot_id"]}
        return {"outcome": "failed_crm", "status": status}
