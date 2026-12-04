"""Deterministic seed data for the mock field-service CRM.

Business taxonomy (what the voice agent and the business use):
    service lines: "hvac", "plumbing", "roofing"

The CRM has its own ideas (see crm.py): it calls hvac "Heating & Air",
serves a stale cached schedule for some days, and loses slot data for
some technicians. Those imperfections are deliberate and documented.
"""

from __future__ import annotations

# Business service line -> CRM service line label
BUSINESS_TO_CRM_LINE = {
    "hvac": "Heating & Air",
    "plumbing": "Plumbing",
    "roofing": "Roofing",
}
CRM_TO_BUSINESS_LINE = {v: k for k, v in BUSINESS_TO_CRM_LINE.items()}

CUSTOMERS = [
    {"customer_id": "C-1001", "name": "Dana Whitfield", "phone": "555-0101",
     "address": "14 Maple St", "member": True},
    {"customer_id": "C-1002", "name": "Marcus Reed", "phone": "555-0102",
     "address": "221 Oak Ave", "member": False},
    {"customer_id": "C-1003", "name": "Priya Nair", "phone": "555-0103",
     "address": "9 Cedar Ct", "member": True},
    {"customer_id": "C-1004", "name": "Tom Okafor", "phone": "555-0104",
     "address": "730 Birch Rd", "member": False},
]

TECHNICIANS = [
    {"tech_id": "T-1", "name": "Sam Delgado", "lines": ["Heating & Air", "Plumbing"]},
    {"tech_id": "T-2", "name": "June Park", "lines": ["Roofing"]},
    # T-3's slot feed is broken upstream: the CRM returns no slot data for
    # this technician at all (documented imperfection #4 in crm.py).
    {"tech_id": "T-3", "name": "Alex Ruiz", "lines": ["Plumbing"], "slot_feed_broken": True},
]

# Authoritative slots: (slot_id, tech_id, day, start, emergency_only)
# day is an ISO date string in the fictional operating week.
SLOTS = [
    {"slot_id": "S-01", "tech_id": "T-1", "day": "2026-12-07", "start": "09:00", "emergency_only": False},
    {"slot_id": "S-02", "tech_id": "T-1", "day": "2026-12-07", "start": "11:00", "emergency_only": False},
    {"slot_id": "S-03", "tech_id": "T-1", "day": "2026-12-07", "start": "19:00", "emergency_only": True},
    {"slot_id": "S-04", "tech_id": "T-1", "day": "2026-12-08", "start": "09:00", "emergency_only": False},
    {"slot_id": "S-05", "tech_id": "T-2", "day": "2026-12-07", "start": "10:00", "emergency_only": False},
    {"slot_id": "S-06", "tech_id": "T-2", "day": "2026-12-08", "start": "13:00", "emergency_only": False},
    {"slot_id": "S-07", "tech_id": "T-1", "day": "2026-12-08", "start": "19:30", "emergency_only": True},
]

# Days whose cached schedule view is stale: the cache still shows S-02 as
# available even though it is already booked (see PREBOOKED).
STALE_CACHE_DAYS = {"2026-12-07"}
STALE_CACHE_AGE_MIN = 240

# A booking that already exists in the CRM before any agent runs.
PREBOOKED = [
    {"job_id": "J-9001", "customer_id": "C-1002", "slot_id": "S-02",
     "service_line": "Heating & Air", "status": "booked"},
]
