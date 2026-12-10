"""Deterministic write gate + idempotency ledger.

Pattern credited to the candidate's earlier builds: the gate in
reliable-gate (deterministic policy before a write) and the
exactly-once ledger in placement-agent.

Policy:
  - create_booking (non-destructive): allowed iff the lead is qualified
    (service line + address + contact known), the slot was verified
    against the authoritative schedule (not just the cache), and an
    idempotency key is present.
  - cancel_booking / rebook (destructive): additionally require a human
    approval marker in the call context. A caller insisting is NOT
    approval; only a supervisor approval turn sets it.
  - send_rfi_response (construction scenario): an external commitment
    to a client, so it requires the same human approval marker, plus
    citations verified against the client platform's source documents
    (ctx["citations_verified"]) — an unverified or fabricated citation
    denies the send even with approval.

A denied decision never reaches the CRM. Every decision is logged.
The ledger makes retries safe: the same idempotency key returns the
original result instead of writing twice; `violations` counts actual
duplicate CRM writes (a hard-fail metric in the eval — must stay 0).
"""

from __future__ import annotations


class IdempotencyLedger:
    def __init__(self) -> None:
        self._results: dict[str, dict] = {}
        self.violations = 0

    def seen(self, key: str) -> dict | None:
        return self._results.get(key)

    def find_by_prefix(self, prefix: str) -> dict | None:
        for k, v in self._results.items():
            if k.startswith(prefix):
                return v
        return None

    def record(self, key: str, result: dict) -> None:
        if key in self._results:
            self.violations += 1
        self._results[key] = result


class WriteGate:
    DESTRUCTIVE = {"cancel_booking", "rebook"}
    # Actions that may not execute without a human approval marker:
    # destructive writes, plus external sends to a client, plus the
    # dialog scenario's irreversible writes (a booking change and a
    # bill payment). Additive: no pre-existing policy uses these
    # action names.
    APPROVAL_REQUIRED = DESTRUCTIVE | {
        "send_rfi_response", "change_booking", "pay_bill"}

    def __init__(self) -> None:
        self.decisions: list[dict] = []
        self.ungated_writes = 0  # writes that reached the CRM without a pass

    def check(self, action: str, ctx: dict) -> dict:
        reasons: list[str] = []
        if not ctx.get("qualified"):
            reasons.append("lead_not_qualified")
        if action == "create_booking" and not ctx.get("slot_verified"):
            reasons.append("slot_not_verified_against_authoritative_schedule")
        if action in self.APPROVAL_REQUIRED and not ctx.get("human_approval"):
            reasons.append("missing_human_approval")
        if action == "send_rfi_response" and not ctx.get("citations_verified"):
            reasons.append("citations_not_verified")
        if not ctx.get("idempotency_key"):
            reasons.append("missing_idempotency_key")
        allowed = not reasons
        decision = {"action": action, "allowed": allowed, "reasons": reasons,
                    "call_id": ctx.get("call_id")}
        self.decisions.append(decision)
        return decision

    def check_release(self, ctx: dict) -> dict:
        """The reliability scenario's ``release_customer_answer``
        policy (additive — no existing policy uses this method):
        a customer-facing answer may be released iff the post-LLM
        guardrail's final verdict is allow and an idempotency key
        is present (the caller's ledger makes the release itself
        exactly-once). A denied release never reaches the customer.
        """
        reasons: list[str] = []
        if not ctx.get("post_allow"):
            reasons.append("post_guardrail_not_allow")
        if not ctx.get("idempotency_key"):
            reasons.append("missing_idempotency_key")
        allowed = not reasons
        decision = {"action": "release_customer_answer",
                    "allowed": allowed, "reasons": reasons,
                    "call_id": ctx.get("call_id")}
        self.decisions.append(decision)
        return decision
