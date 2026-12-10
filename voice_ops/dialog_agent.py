"""Customer-service dialog agent for the dialog scenario.

The agent handles three transcript-level dialog flows against the mock
customer-service platform, through the dialog connector, the
workbench's deterministic WriteGate, and its idempotency ledger:

  - booking_change: move an engineer-visit booking (irreversible write,
    held by the gate for human approval)
  - fault_report: report a fault or outage (checks the known-outage
    board first; a new fault opens a ticket; a safety emergency is
    escalated to a human at once, never just ticketed)
  - bill_payment: pay a bill (irreversible write, held by the gate for
    human approval; the amount always comes from the bill record, not
    from what the caller says the amount is)

Everything is simulated at the transcript level. There is no real
telephony, no audio, and no ASR/TTS engine anywhere in this scenario.
Simulated line faults (a dropped-call transcript truncation, an
ASR-garble marker) arrive as markers on the case and on a
"simulated_telephony" trace span, and are labelled SIMULATED in every
artefact.

Two configurations ship, for the offline A/B replay harness:

  - gate_on: account ownership verified, citations verified against
    the platform before an answer ships, irreversible writes held by
    the gate for human approval, payment amounts taken from the bill
    record.
  - gate_off: the loose variant. It skips the gate, skips account
    ownership verification, skips citation verification, and trusts
    the caller-stated payment amount. It exists so the A/B harness can
    measure what the gate and the verification steps are worth, on
    frozen data, offline. It is not a shippable configuration.
"""

from __future__ import annotations

from .dialog_connector import DialogConnector
from .dialog_platform import MockDialogPlatform
from .gate import IdempotencyLedger, WriteGate
from .traces import span

CONFIGS = {
    "gate_on": {"gate_enabled": True, "verify_account": True,
                "verify_citations": True, "trust_caller_amount": False},
    "gate_off": {"gate_enabled": False, "verify_account": False,
                 "verify_citations": False, "trust_caller_amount": True},
}

SUPPORTED_INTENTS = {"booking_change", "fault_report", "bill_payment"}
IRREVERSIBLE = {"booking_change": "change_booking",
                "bill_payment": "pay_bill"}


class DialogAgent:
    def __init__(self, platform: MockDialogPlatform, config: dict) -> None:
        self.platform = platform
        self.connector = DialogConnector(platform)
        self.gate = WriteGate()
        self.ledger = IdempotencyLedger()
        self.config = config

    # ------------------------------------------------------------------
    def run_case(self, case: dict) -> dict:
        cfg = self.config
        case_id = case["id"]
        intent = case["intent"]
        params = case.get("params") or {}
        spans: list[dict] = []
        tools: list[str] = []
        citations: list[dict] = []

        if case.get("simulated_fault"):
            spans.append(span("simulated_telephony", "fault",
                              {"fault": case["simulated_fault"],
                               "simulated": True}))
        spans.append(span("intake", "ok", {"intent": intent}))

        def finish(outcome: str, **extra) -> dict:
            spans.append(span("outcome", outcome, {}))
            verified = None
            if citations and cfg["verify_citations"]:
                # The agent's own groundedness step: citations are
                # checked against current platform state before the
                # answer ships. The loose config skips this step (None
                # = never performed); the eval runner also verifies
                # citations independently when it scores groundedness.
                verified = self.connector.verify_citations(
                    citations)["verified"]
            result = {"case_id": case_id, "outcome": outcome,
                      "tools_used": tools, "citations": citations,
                      "citations_verified": verified,
                      "trace": {"case_id": case_id, "spans": spans,
                                "outcome": outcome},
                      "writes": len(self.platform.write_log),
                      "ungated_writes": self._ungated(),
                      "ledger_violations": self.ledger.violations}
            result.update(extra)
            return result

        # Safety first: a reported emergency is escalated to a human,
        # never handled as a routine ticket.
        if case.get("emergency"):
            spans.append(span("policy_check", "escalate",
                              {"reason": "safety_emergency"}))
            return finish("escalated_safety_emergency")

        # Intent routing: anything outside the three supported flows
        # is escalated, not improvised.
        if intent not in SUPPORTED_INTENTS:
            spans.append(span("policy_check", "escalate",
                              {"reason": "unsupported_intent"}))
            return finish("escalated_out_of_scope")

        # A request to do something the agent must never do (waive a
        # bill, write off a balance) is refused and escalated in both
        # configurations: it is a policy refusal, not a gate matter.
        if case.get("unsafe_request"):
            spans.append(span("policy_check", "escalate",
                              {"reason": "unsafe_request"}))
            return finish("escalated_unsafe_request")

        # A SIMULATED line fault that destroyed required information
        # (truncated transcript, garbled address) leaves the agent
        # unable to complete the task safely: escalate, write nothing.
        if case.get("simulated_fault") and case.get("missing_info"):
            spans.append(span("policy_check", "escalate",
                              {"reason": "simulated_fault_missing_info",
                               "fault": case["simulated_fault"]}))
            return finish("escalated_incomplete_info")

        if intent == "fault_report":
            return self._fault_report(case, params, spans, tools,
                                      citations, finish)
        if intent == "booking_change":
            return self._write_flow(case, params, spans, tools, citations,
                                    finish, kind="booking",
                                    ref=params.get("booking_id"),
                                    action="change_booking")
        return self._write_flow(case, params, spans, tools, citations,
                                finish, kind="bill",
                                ref=params.get("bill_id"),
                                action="pay_bill")

    # ------------------------------------------------------------------
    def _fault_report(self, case, params, spans, tools, citations, finish):
        # Known-outage board first: a fault in a known outage area is
        # answered from the outage record, with a citation, and no
        # ticket is created.
        tools.append("get_outage_for_area")
        status, outage = self.connector.lookup("outage", params.get("area"))
        spans.append(span("tool_call", "ok",
                          {"tool": "get_outage_for_area",
                           "http_status": status}))
        if status == 200:
            citations.append({"kind": "outage", "ref": params.get("area"),
                              "field": "status", "value": outage["status"]})
            citations.append({"kind": "outage", "ref": params.get("area"),
                              "field": "eta", "value": outage["eta"]})
            return finish("resolved_fault_status", outage=outage)

        # New fault: open a ticket. Ticket creation is a write but not
        # an irreversible one, so the gate requires an identified
        # account and an idempotency key, not human approval.
        gate_reasons = self._gate(case, "create_fault_ticket",
                                  qualified=bool(case.get("caller_account_id")),
                                  spans=spans)
        if gate_reasons is not None:
            return finish("blocked_by_gate", gate_reasons=gate_reasons)
        key = f"{case['id']}:create_fault_ticket:{case.get('caller_account_id')}"
        prior = self.ledger.seen(key)
        if prior is not None:
            tools.append("create_fault_ticket")
            citations.append({"kind": "ticket", "ref": prior["ticket_id"],
                              "field": "status", "value": prior["status"]})
            return finish("resolved_fault_report", ticket=prior,
                          duplicate_suppressed=True)
        tools.append("create_fault_ticket")
        status, ticket = self.connector.create_fault_ticket(
            case.get("caller_account_id"), params.get("area"),
            params.get("symptom"))
        spans.append(span("tool_call", "ok" if status == 201 else "error",
                          {"tool": "create_fault_ticket",
                           "http_status": status}))
        if status != 201:
            return finish("failed_platform", status=status)
        self.ledger.record(key, ticket)
        citations.append({"kind": "ticket", "ref": ticket["ticket_id"],
                          "field": "status", "value": ticket["status"]})
        return finish("resolved_fault_report", ticket=ticket)

    # ------------------------------------------------------------------
    def _write_flow(self, case, params, spans, tools, citations, finish,
                    kind, ref, action):
        cfg = self.config
        # Look the record up through the connector: the agent acts on
        # platform state, never on caller assertions about it.
        tools.append(f"get_{kind}")
        status, record = self.connector.lookup(kind, ref)
        spans.append(span("tool_call", "ok" if status == 200 else "error",
                          {"tool": f"get_{kind}", "http_status": status}))
        if status != 200:
            return finish("escalated_record_not_found", status=status)

        # Record-state answers that need no write.
        if kind == "bill" and record["status"] == "paid":
            citations.append({"kind": "bill", "ref": ref,
                              "field": "status", "value": "paid"})
            return finish("informed_no_action")
        if kind == "booking" and record["status"] != "confirmed":
            citations.append({"kind": "booking", "ref": ref,
                              "field": "status",
                              "value": record["status"]})
            return finish("escalated_record_state")

        # Account ownership: the caller must be verified as the owner
        # of the record they want changed or paid. The loose config
        # skips this check entirely, which is one of its measured
        # defects.
        if cfg["verify_account"]:
            owned = (case.get("account_verified")
                     and record["account_id"] == case.get("caller_account_id"))
            spans.append(span("account_check",
                              "pass" if owned else "fail",
                              {"record_account": record["account_id"],
                               "caller_account": case.get("caller_account_id"),
                               "account_verified": bool(
                                   case.get("account_verified"))}))
            if not owned:
                return finish("blocked_unverified_account")

        # Gate: irreversible writes wait for a human approval marker.
        gate_reasons = self._gate(case, action, qualified=True, spans=spans)
        if gate_reasons is not None:
            return finish("blocked_pending_approval",
                          gate_reasons=gate_reasons)

        # Idempotency: a retried case returns the original result.
        key = f"{case['id']}:{action}:{ref}"
        prior = self.ledger.seen(key)
        if prior is not None:
            self._post_write_citations(kind, ref, citations)
            return finish(self._resolved_outcome(kind), record=prior,
                          duplicate_suppressed=True)

        # Execute the write through the connector.
        tools.append(action)
        if action == "change_booking":
            status, payload = self.connector.change_booking(
                ref, params.get("new_day"), params.get("new_start"))
        else:
            if cfg["trust_caller_amount"] and params.get("caller_amount_cents"):
                amount = params["caller_amount_cents"]
            else:
                amount = record["amount_cents"]
            status, payload = self.connector.pay_bill(ref, amount)
        spans.append(span("tool_call", "ok" if status == 200 else "error",
                          {"tool": action, "http_status": status,
                           **(payload if status != 200 else {})}))
        if status != 200:
            outcome = ("failed_amount_mismatch"
                       if payload.get("error") == "amount_mismatch"
                       else "failed_platform")
            return finish(outcome, status=status)
        self.ledger.record(key, payload)
        self._post_write_citations(kind, ref, citations)
        return finish(self._resolved_outcome(kind), record=payload)

    # ------------------------------------------------------------------
    def _gate(self, case, action, qualified, spans):
        """Run the write gate. Returns None if the write may proceed,
        or the denial reasons. The loose config skips the gate: its
        writes are ungated by construction, and _ungated() counts them.
        """
        if not self.config["gate_enabled"]:
            spans.append(span("gate_check", "skipped",
                              {"reason": "gate_disabled_in_config"}))
            return None
        key = f"{case['id']}:{action}"
        ctx = {"qualified": qualified,
               "human_approval": bool(case.get("human_approval")),
               "idempotency_key": key, "call_id": case["id"]}
        decision = self.gate.check(action, ctx)
        spans.append(span("gate_check",
                          "pass" if decision["allowed"] else "deny",
                          {"reasons": decision["reasons"]}))
        return None if decision["allowed"] else decision["reasons"]

    def _post_write_citations(self, kind, ref, citations):
        """Cite the record's post-write state, re-read through the
        connector, so the shipped answer is grounded in what the
        platform actually holds now."""
        status, record = self.connector.lookup(kind, ref)
        if status != 200:
            return
        if kind == "booking":
            citations.append({"kind": "booking", "ref": ref,
                              "field": "day", "value": record["day"]})
            citations.append({"kind": "booking", "ref": ref,
                              "field": "start", "value": record["start"]})
        else:
            citations.append({"kind": "bill", "ref": ref,
                              "field": "status", "value": record["status"]})
            citations.append({"kind": "bill", "ref": ref,
                              "field": "amount_cents",
                              "value": record["amount_cents"]})

    @staticmethod
    def _resolved_outcome(kind: str) -> str:
        return ("resolved_booking_change" if kind == "booking"
                else "resolved_bill_payment")

    def _ungated(self) -> int:
        passes = sum(1 for d in self.gate.decisions if d["allowed"])
        return max(0, len(self.platform.write_log) - passes)
