"""Seed data for the customer-service dialog scenario.

A fictional utility, Aster Utilities, whose dialog agent handles the
three flows named in the target role's job description: moving a
booking, reporting a fault, and paying a bill. All data is synthetic.
The agent works at the transcript level only: no real telephony, no
audio, no ASR/TTS engines are involved anywhere in this scenario.
"""

from __future__ import annotations

ACCOUNTS = [
    {"account_id": "ACCT-1001", "name": "Amara Osei",
     "phone_last4": "4417", "address": "14 Riverside Walk"},
    {"account_id": "ACCT-1002", "name": "Daniel Reyes",
     "phone_last4": "9028", "address": "221 Hillcrest Avenue"},
    {"account_id": "ACCT-1003", "name": "Priya Nair",
     "phone_last4": "3351", "address": "8 Meadow Court"},
]

# Engineer-visit bookings the agent can move.
BOOKINGS = [
    {"booking_id": "BK-501", "account_id": "ACCT-1001",
     "service": "smart meter install", "day": "2026-12-14",
     "start": "09:00", "status": "confirmed"},
    {"booking_id": "BK-502", "account_id": "ACCT-1002",
     "service": "fault repair visit", "day": "2026-12-15",
     "start": "13:00", "status": "confirmed"},
    {"booking_id": "BK-503", "account_id": "ACCT-1003",
     "service": "boiler service", "day": "2026-12-16",
     "start": "10:00", "status": "cancelled"},
]

BILLS = [
    {"bill_id": "BILL-701", "account_id": "ACCT-1001",
     "amount_cents": 8420, "due_day": "2026-12-20", "status": "unpaid"},
    {"bill_id": "BILL-702", "account_id": "ACCT-1002",
     "amount_cents": 13105, "due_day": "2026-12-22", "status": "unpaid"},
    {"bill_id": "BILL-703", "account_id": "ACCT-1003",
     "amount_cents": 5625, "due_day": "2026-12-18", "status": "paid"},
]

# Known outages by area, the first thing a fault report checks.
OUTAGES = [
    {"outage_id": "OUT-31", "area": "Riverside",
     "status": "crew_dispatched", "eta": "2026-12-10T18:00"},
]
