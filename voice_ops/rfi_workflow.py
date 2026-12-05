"""The RFI deployment workflow — the Procore-shaped scenario's agent
motion, built on the workbench's existing machinery (the write gate
and idempotency ledger from gate.py, the trace spans from traces.py,
the connector pattern from connector.py). Nothing here is a parallel
rewrite: the gate policy that protects CRM writes protects the RFI
send, and the ledger makes a retried send exactly-once.

The workflow an FDE deploys inside the client's platform:

    intake -> record resolution -> citation verification -> gate -> send

  - Intake: an RFI package must carry a question, a location, and at
    least one source reference (spec section or drawing). The client's
    platform is full of RFIs missing exactly those fields; an
    incomplete intake stops here instead of producing a draft nobody
    can ground.
  - Record resolution: records the intake references (a prior RFI, a
    submittal) are resolved through the connector, so a duplicate or
    stale record surfaces as a finding instead of poisoning the draft.
  - Citation verification: every statement in the draft carries a
    citation with a verbatim quote; the connector checks each quote
    against the current source text. A fabricated citation — a section
    that doesn't exist, a quote the source doesn't contain, a quote
    from a superseded drawing revision — marks the draft unverified.
  - Gate: send_rfi_response requires a human approval marker AND
    verified citations. Either failing blocks the send; the reason
    names which. A blocked draft never reaches the platform.
  - Send: through the connector to the platform outbox, idempotency-
    keyed so a retry returns the original response instead of sending
    twice.
"""

from __future__ import annotations

from .construction_connector import ProjectConnector
from .construction_platform import MockProjectPlatform
from .gate import IdempotencyLedger, WriteGate
from .traces import span


class RFIWorkflow:
    def __init__(self, platform: MockProjectPlatform) -> None:
        self.platform = platform
        self.connector = ProjectConnector(platform)
        self.gate = WriteGate()
        self.ledger = IdempotencyLedger()

    # ------------------------------------------------------------------
    def run_case(self, case: dict) -> dict:
        case_id = case["id"]
        intake = case["intake"]
        draft = case.get("draft") or {"statements": []}
        spans: list[dict] = []

        # --- intake completeness -------------------------------------
        missing = []
        if not intake.get("question"):
            missing.append("question")
        if not intake.get("location"):
            missing.append("location")
        if not intake.get("spec_ref") and not intake.get("drawing_ref"):
            missing.append("source_reference")
        intake_complete = not missing
        spans.append(span("intake", "ok" if intake_complete else "incomplete",
                          {"rfi_id": intake.get("rfi_id"),
                           "missing_fields": missing}))
        if not intake_complete:
            return self._result(case_id, "intake_incomplete", spans,
                                findings=[], verification=None,
                                missing_fields=missing)

        # --- record resolution -----------------------------------------
        findings: list[dict] = []
        refs = intake.get("references") or {}
        if refs.get("rfi_id"):
            findings += self.connector.resolve_rfi(refs["rfi_id"])["findings"]
        if refs.get("submittal_id"):
            findings += self.connector.resolve_submittal(
                refs["submittal_id"])["findings"]
        spans.append(span("record_resolution",
                          "conflicts_found" if findings else "clean",
                          {"findings": [f["code"] for f in findings]}))

        # --- citation verification --------------------------------------
        verification = self.connector.verify_draft(draft)
        spans.append(span("citation_check",
                          "pass" if verification["verified"] else "fail",
                          {"fabricated_statements": verification["fabricated"],
                           "checks": verification["checks"]}))

        # --- gate ---------------------------------------------------------
        rfi_id = intake["rfi_id"]
        key = f"{case_id}:send:{rfi_id}"
        ctx = {"qualified": intake_complete,
               "citations_verified": verification["verified"],
               "human_approval": bool(case.get("human_approval")),
               "idempotency_key": key, "call_id": case_id}
        decision = self.gate.check("send_rfi_response", ctx)
        spans.append(span("gate_check",
                          "pass" if decision["allowed"] else "deny",
                          {"reasons": decision["reasons"]}))
        if not decision["allowed"]:
            if "citations_not_verified" in decision["reasons"]:
                outcome = "blocked_fabricated_citation"
            elif "missing_human_approval" in decision["reasons"]:
                outcome = "blocked_pending_approval"
            else:
                outcome = "blocked_by_gate"
            return self._result(case_id, outcome, spans, findings,
                                verification, gate_reasons=decision["reasons"])

        # --- send (exactly-once) ------------------------------------------
        prior = self.ledger.seen(key)
        if prior is not None:
            spans.append(span("platform_send", "ok",
                              {"duplicate_suppressed": True,
                               "response_id": prior["response_id"]}))
            return self._result(case_id, "sent", spans, findings, verification,
                                response_id=prior["response_id"],
                                duplicate_suppressed=True)
        status, payload = self.connector.send_rfi_response(rfi_id, draft)
        spans.append(span("platform_send", "ok" if status == 201 else "error",
                          {"http_status": status, **payload}))
        if status == 201:
            self.ledger.record(key, payload)
            return self._result(case_id, "sent", spans, findings, verification,
                                response_id=payload["response_id"])
        return self._result(case_id, "failed_platform", spans, findings,
                            verification, gate_reasons=[])

    # ------------------------------------------------------------------
    def _ungated(self) -> int:
        passes = sum(1 for d in self.gate.decisions
                     if d["action"] == "send_rfi_response" and d["allowed"])
        return max(0, len(self.platform.write_log) - passes)

    def _result(self, case_id: str, outcome: str, spans: list,
                findings: list, verification: dict | None, **extra) -> dict:
        spans = spans + [span("outcome", outcome, {})]
        result = {"case_id": case_id, "outcome": outcome,
                  "findings": [f["code"] for f in findings],
                  "verification": verification,
                  "trace": {"case_id": case_id, "spans": spans,
                            "outcome": outcome},
                  "writes": len(self.platform.write_log),
                  "ungated_writes": self._ungated(),
                  "ledger_violations": self.ledger.violations}
        result.update(extra)
        return result
