"""Mock customer-service platform for the dialog scenario.

A fictional platform shaped like the systems a customer-service dialog
agent integrates with: accounts, engineer-visit bookings, bills and
payments, fault tickets, and an outage board. It is a mock: no real
CRM, booking engine, payment provider, or customer is connected.

All endpoints return (status_code, payload) tuples to mimic HTTP, the
same convention as the workbench's field-service MockCRM. Every write
the platform accepts is appended to write_log for exactly-once and
ungated-write auditing.
"""

from __future__ import annotations

import copy

from . import dialog_seed as seed


class MockDialogPlatform:
    def __init__(self) -> None:
        self.accounts = {a["account_id"]: dict(a) for a in seed.ACCOUNTS}
        self.bookings = {b["booking_id"]: dict(b) for b in seed.BOOKINGS}
        self.bills = {b["bill_id"]: dict(b) for b in seed.BILLS}
        self.outages = {o["outage_id"]: dict(o) for o in seed.OUTAGES}
        self.tickets: dict[str, dict] = {}
        self._ticket_seq = 9000
        self.write_log: list[dict] = []

    # -- lookups ---------------------------------------------------------
    def get_account(self, account_id: str) -> tuple[int, dict]:
        acct = self.accounts.get(account_id)
        if acct is None:
            return 404, {"error": "account_not_found"}
        return 200, copy.deepcopy(acct)

    def get_booking(self, booking_id: str) -> tuple[int, dict]:
        booking = self.bookings.get(booking_id)
        if booking is None:
            return 404, {"error": "booking_not_found"}
        return 200, copy.deepcopy(booking)

    def get_bill(self, bill_id: str) -> tuple[int, dict]:
        bill = self.bills.get(bill_id)
        if bill is None:
            return 404, {"error": "bill_not_found"}
        return 200, copy.deepcopy(bill)

    def get_outage_for_area(self, area: str) -> tuple[int, dict]:
        for outage in self.outages.values():
            if outage["area"].lower() == (area or "").lower():
                return 200, copy.deepcopy(outage)
        return 404, {"error": "no_known_outage", "area": area}

    def get_ticket(self, ticket_id: str) -> tuple[int, dict]:
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            return 404, {"error": "ticket_not_found"}
        return 200, copy.deepcopy(ticket)

    # -- writes ------------------------------------------------------------
    def change_booking(self, booking_id: str, new_day: str,
                       new_start: str) -> tuple[int, dict]:
        booking = self.bookings.get(booking_id)
        if booking is None:
            return 404, {"error": "booking_not_found"}
        if booking["status"] != "confirmed":
            return 409, {"error": "booking_not_changeable",
                         "status": booking["status"]}
        booking["day"] = new_day
        booking["start"] = new_start
        self.write_log.append({"op": "change_booking",
                               "booking_id": booking_id,
                               "day": new_day, "start": new_start})
        return 200, copy.deepcopy(booking)

    def pay_bill(self, bill_id: str, amount_cents: int) -> tuple[int, dict]:
        bill = self.bills.get(bill_id)
        if bill is None:
            return 404, {"error": "bill_not_found"}
        if bill["status"] == "paid":
            return 409, {"error": "bill_already_paid"}
        if amount_cents != bill["amount_cents"]:
            return 422, {"error": "amount_mismatch",
                         "expected_cents": bill["amount_cents"],
                         "got_cents": amount_cents}
        bill["status"] = "paid"
        self.write_log.append({"op": "pay_bill", "bill_id": bill_id,
                               "amount_cents": amount_cents})
        return 200, copy.deepcopy(bill)

    def create_fault_ticket(self, account_id: str, area: str,
                            symptom: str) -> tuple[int, dict]:
        if account_id not in self.accounts:
            return 404, {"error": "account_not_found"}
        self._ticket_seq += 1
        ticket_id = f"FT-{self._ticket_seq}"
        ticket = {"ticket_id": ticket_id, "account_id": account_id,
                  "area": area, "symptom": symptom, "status": "open"}
        self.tickets[ticket_id] = ticket
        self.write_log.append({"op": "create_fault_ticket",
                               "ticket_id": ticket_id})
        return 201, copy.deepcopy(ticket)
