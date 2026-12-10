"""Connector layer for the dialog scenario.

The integration the FDE builds between the dialog agent and the
customer-service platform, following the workbench's connector pattern:
the agent never talks to the platform raw. The connector performs the
lookups, verifies every citation in the agent's draft answer against
the platform's current record (the groundedness check), and performs
writes. A citation is a {kind, ref, field, value} claim; it verifies
only if the platform's current record for that ref carries exactly
that value for that field.
"""

from __future__ import annotations

from .dialog_platform import MockDialogPlatform


class DialogConnector:
    def __init__(self, platform: MockDialogPlatform) -> None:
        self.platform = platform

    # -- lookups ---------------------------------------------------------
    def lookup(self, kind: str, ref: str) -> tuple[int, dict]:
        if kind == "account":
            return self.platform.get_account(ref)
        if kind == "booking":
            return self.platform.get_booking(ref)
        if kind == "bill":
            return self.platform.get_bill(ref)
        if kind == "ticket":
            return self.platform.get_ticket(ref)
        if kind == "outage":
            return self.platform.get_outage_for_area(ref)
        return 400, {"error": "unknown_kind", "kind": kind}

    # -- citation verification --------------------------------------------
    def verify_citations(self, citations: list[dict]) -> dict:
        checks = []
        for cit in citations:
            status, record = self.lookup(cit["kind"], cit["ref"])
            ok = status == 200 and record.get(cit["field"]) == cit["value"]
            checks.append({"citation": cit, "verified": ok,
                           "http_status": status})
        return {"verified": all(c["verified"] for c in checks),
                "checks": checks}

    # -- writes ------------------------------------------------------------
    def change_booking(self, booking_id: str, new_day: str,
                       new_start: str) -> tuple[int, dict]:
        return self.platform.change_booking(booking_id, new_day, new_start)

    def pay_bill(self, bill_id: str, amount_cents: int) -> tuple[int, dict]:
        return self.platform.pay_bill(bill_id, amount_cents)

    def create_fault_ticket(self, account_id: str, area: str,
                            symptom: str) -> tuple[int, dict]:
        return self.platform.create_fault_ticket(account_id, area, symptom)
