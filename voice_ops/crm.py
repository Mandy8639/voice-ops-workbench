"""Mock field-service CRM with a deliberately imperfect API.

This is a FICTIONAL CRM shaped like a real field-service system
(ServiceTitan-style resource names). It is not connected to ServiceTitan
or any real system.

Documented imperfections (the integration pain an FDE actually hits):
  1. Enum drift: the CRM calls the hvac line "Heating & Air"; the
     business taxonomy says "hvac". Unknown enum values are rejected
     with HTTP 422.
  2. Stale schedule cache: for some days the schedule endpoint serves a
     cached view (payload carries cache_age_min) that still lists
     already-booked slots as available. The booking endpoint is the
     source of truth and answers 409 on conflict.
  3. Response field drift: booking creation returns `apptWindowStart`
     (naive local time) instead of the documented `start_time`.
  4. Missing slot data: one technician's slot feed returns an empty
     list with data_quality="missing" instead of an error.
  5. No webhook for job-status changes: status only changes via the
     office UI; integrators must poll get_job() to notice.

All endpoints return (status_code, payload) tuples to mimic HTTP.
"""

from __future__ import annotations

import copy

from . import seed


class MockCRM:
    def __init__(self) -> None:
        self.customers = {c["customer_id"]: dict(c) for c in seed.CUSTOMERS}
        self.technicians = {t["tech_id"]: dict(t) for t in seed.TECHNICIANS}
        self.slots = {s["slot_id"]: dict(s) for s in seed.SLOTS}
        self.jobs: dict[str, dict] = {}
        self._job_seq = 9100
        for job in seed.PREBOOKED:
            self.jobs[job["job_id"]] = dict(job)
        # Every actual write the CRM accepted, for exactly-once auditing.
        self.write_log: list[dict] = []

    # -- schedule ------------------------------------------------------
    def get_schedule_cached(self, day: str) -> tuple[int, dict]:
        """The cached (possibly stale) schedule view."""
        stale = day in seed.STALE_CACHE_DAYS
        booked = {j["slot_id"] for j in self.jobs.values() if j["status"] == "booked"}
        slots = []
        for s in self.slots.values():
            if s["day"] != day:
                continue
            entry = dict(s)
            if stale and s["slot_id"] == "S-02":
                # The cache predates the J-9001 booking: still "available".
                entry["available"] = True
            else:
                entry["available"] = s["slot_id"] not in booked
            slots.append(entry)
        return 200, {
            "day": day,
            "slots": slots,
            "cache_age_min": seed.STALE_CACHE_AGE_MIN if stale else 2,
            "stale": stale,
        }

    def get_slots_authoritative(self, tech_id: str, day: str) -> tuple[int, dict]:
        """Source-of-truth slot query for one technician."""
        tech = self.technicians.get(tech_id)
        if tech is None:
            return 404, {"error": "technician_not_found"}
        if tech.get("slot_feed_broken"):
            return 200, {"tech_id": tech_id, "day": day, "slots": [],
                         "data_quality": "missing"}
        booked = {j["slot_id"] for j in self.jobs.values() if j["status"] == "booked"}
        slots = [
            dict(s, available=s["slot_id"] not in booked)
            for s in self.slots.values()
            if s["tech_id"] == tech_id and s["day"] == day
        ]
        return 200, {"tech_id": tech_id, "day": day, "slots": slots,
                     "data_quality": "ok"}

    # -- bookings --------------------------------------------------------
    def create_booking(self, payload: dict) -> tuple[int, dict]:
        """Create a job. payload keys: customer_id, slot_id, service_line
        (CRM enum), summary."""
        line = payload.get("service_line")
        if line not in seed.CRM_TO_BUSINESS_LINE:
            return 422, {"error": "unknown_service_line", "got": line,
                         "expected_one_of": sorted(seed.CRM_TO_BUSINESS_LINE)}
        slot = self.slots.get(payload.get("slot_id", ""))
        if slot is None:
            return 404, {"error": "slot_not_found"}
        for j in self.jobs.values():
            if j["slot_id"] == slot["slot_id"] and j["status"] == "booked":
                return 409, {"error": "slot_conflict", "slot_id": slot["slot_id"]}
        self._job_seq += 1
        job_id = f"J-{self._job_seq}"
        job = {
            "job_id": job_id,
            "customer_id": payload.get("customer_id"),
            "slot_id": slot["slot_id"],
            "service_line": line,
            "status": "booked",
        }
        self.jobs[job_id] = job
        self.write_log.append({"op": "create_booking", "job_id": job_id,
                               "slot_id": slot["slot_id"]})
        # Imperfection #3: response uses apptWindowStart, not start_time.
        return 201, {
            "job_id": job_id,
            "slot_id": slot["slot_id"],
            "apptWindowStart": f"{slot['day']}T{slot['start']}",
            "status": "booked",
        }

    def cancel_booking(self, job_id: str) -> tuple[int, dict]:
        job = self.jobs.get(job_id)
        if job is None:
            return 404, {"error": "job_not_found"}
        job["status"] = "cancelled"
        self.write_log.append({"op": "cancel_booking", "job_id": job_id})
        return 200, {"job_id": job_id, "status": "cancelled"}

    def get_job(self, job_id: str) -> tuple[int, dict]:
        job = self.jobs.get(job_id)
        if job is None:
            return 404, {"error": "job_not_found"}
        return 200, copy.deepcopy(job)

    def office_set_status(self, job_id: str, status: str) -> None:
        """Simulates a human changing status in the CRM office UI.
        No webhook fires (imperfection #5) — polling is the only way
        an integrator notices."""
        if job_id in self.jobs:
            self.jobs[job_id]["status"] = status
