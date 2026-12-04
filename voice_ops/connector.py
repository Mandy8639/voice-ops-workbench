"""The integration layer — the connector the FDE "builds".

Wraps the imperfect mock CRM and does the unglamorous work:
  - normalizes enum + field drift between the business and the CRM
  - refuses to trust the stale schedule cache: slots are re-verified
    against the authoritative endpoint before any booking
  - receives webhooks (call.completed, job.created) and runs
    event-driven triggers (missed call -> follow-up task)
  - polls for job-status changes the CRM never webhooks, and
  - reconciles business records vs CRM records, surfacing every
    mismatch with a resolution instead of silently dropping it.
"""

from __future__ import annotations

from . import seed
from .crm import MockCRM

RESOLUTIONS = {
    "enum_mismatch": "normalize_business_record_to_crm_enum",
    "missing_in_crm": "escalate_for_manual_recreate",
    "missing_in_business": "import_crm_record_into_business_view",
    "status_drift": "accept_crm_status_and_notify_customer",
    "slot_double_booked": "escalate_for_manual_rebook",
    "stale_cache_slot": "trust_authoritative_schedule",
}


def mismatch(code: str, ref: str, detail: str) -> dict:
    return {"code": code, "ref": ref, "detail": detail,
            "resolution": RESOLUTIONS[code]}


class ReconciliationLog:
    def __init__(self) -> None:
        self.entries: list[dict] = []

    def add(self, code: str, ref: str, detail: str) -> dict:
        entry = mismatch(code, ref, detail)
        self.entries.append(entry)
        return entry


class CRMConnector:
    def __init__(self, crm: MockCRM) -> None:
        self.crm = crm
        self.recon = ReconciliationLog()
        self.tasks: list[dict] = []           # event-trigger outputs
        self._known_status: dict[str, str] = {}

    # -- normalization ---------------------------------------------------
    @staticmethod
    def to_crm_line(business_line: str) -> str:
        return seed.BUSINESS_TO_CRM_LINE[business_line]

    @staticmethod
    def to_business_line(crm_line: str) -> str:
        return seed.CRM_TO_BUSINESS_LINE[crm_line]

    @staticmethod
    def normalize_booking_response(payload: dict) -> dict:
        """Fixes response field drift (apptWindowStart -> start_time)."""
        out = dict(payload)
        if "apptWindowStart" in out:
            out["start_time"] = out.pop("apptWindowStart")
        return out

    # -- slot verification -------------------------------------------------
    def find_verified_slot(self, business_line: str, day: str,
                           emergency: bool,
                           preferred_start: str | None = None) -> dict:
        """Returns {slot, verified, source, notes}. A slot is only
        returned if the authoritative schedule confirms availability."""
        crm_line = self.to_crm_line(business_line)
        _, cached = self.crm.get_schedule_cached(day)
        notes: list[str] = []
        cache_trusted = not cached["stale"] and cached["cache_age_min"] <= 30
        if not cache_trusted:
            notes.append(f"schedule cache untrusted (stale={cached['stale']}, "
                         f"age={cached['cache_age_min']}min); revalidating")
        for tech in self.crm.technicians.values():
            if crm_line not in tech["lines"]:
                continue
            _, auth = self.crm.get_slots_authoritative(tech["tech_id"], day)
            if auth["data_quality"] == "missing":
                notes.append(f"slot feed missing for tech {tech['tech_id']}; skipped")
                continue
            candidates = []
            for slot in auth["slots"]:
                if slot["emergency_only"] and not emergency:
                    continue
                # Cross-check the cache view: if it claimed a booked
                # slot was available, that is a reconciliation finding.
                for c in cached["slots"]:
                    if (c["slot_id"] == slot["slot_id"] and c["available"]
                            and not slot["available"]):
                        self.recon.add(
                            "stale_cache_slot", slot["slot_id"],
                            "cache showed slot available; authoritative "
                            "schedule shows it booked")
                if slot["available"]:
                    candidates.append(slot)
            if candidates:
                candidates.sort(
                    key=lambda s: 0 if s["start"] == preferred_start else 1)
                slot = candidates[0]
                return {"slot": slot, "verified": True,
                        "source": "authoritative" if not cache_trusted else "cache+authoritative",
                        "notes": notes}
        return {"slot": None, "verified": False, "source": "authoritative",
                "notes": notes + ["no verified slot available"]}

    def book(self, customer_id: str, slot_id: str, business_line: str,
             summary: str) -> tuple[int, dict]:
        status, payload = self.crm.create_booking({
            "customer_id": customer_id,
            "slot_id": slot_id,
            "service_line": self.to_crm_line(business_line),
            "summary": summary,
        })
        if status == 201:
            payload = self.normalize_booking_response(payload)
            self._known_status[payload["job_id"]] = "booked"
        return status, payload

    def cancel(self, job_id: str) -> tuple[int, dict]:
        status, payload = self.crm.cancel_booking(job_id)
        if status == 200:
            self._known_status[job_id] = "cancelled"
        return status, payload

    # -- webhooks + event triggers -----------------------------------------
    def handle_webhook(self, event_type: str, payload: dict) -> dict:
        """Webhook receiver. call.completed with a missed/failed outcome
        fires the event-driven trigger that creates a follow-up task."""
        result = {"event": event_type, "handled": True, "triggered": None}
        if event_type == "call.completed" and payload.get("outcome") in {"missed", "failed"}:
            task = {"task": "follow_up_call", "call_id": payload.get("call_id"),
                    "reason": f"call outcome was {payload.get('outcome')}"}
            self.tasks.append(task)
            result["triggered"] = task
        return result

    def poll_job_status(self, job_id: str) -> dict | None:
        """The CRM never webhooks status changes, so we poll. A drift
        between the last known status and the CRM's is surfaced."""
        status, job = self.crm.get_job(job_id)
        if status != 200:
            return None
        known = self._known_status.get(job_id)
        if known is not None and job["status"] != known:
            entry = self.recon.add(
                "status_drift", job_id,
                f"business view says {known}; CRM says {job['status']} "
                "(changed in office UI, no webhook)")
            self._known_status[job_id] = job["status"]
            return entry
        self._known_status[job_id] = job["status"]
        return None


def reconcile(business_records: list[dict], crm_jobs: list[dict]) -> list[dict]:
    """Pure reconciliation: business view vs CRM view. Every mismatch is
    returned with a resolution; nothing is silently dropped."""
    out: list[dict] = []
    crm_by_id = {j["job_id"]: j for j in crm_jobs}
    biz_by_id = {b["job_id"]: b for b in business_records}
    for b in business_records:
        job = crm_by_id.get(b["job_id"])
        if job is None:
            out.append(mismatch("missing_in_crm", b["job_id"],
                                "business record has no matching CRM job"))
            continue
        biz_line_crm = seed.BUSINESS_TO_CRM_LINE.get(b["service_line"], b["service_line"])
        if biz_line_crm != job["service_line"]:
            out.append(mismatch(
                "enum_mismatch", b["job_id"],
                f"business line {b['service_line']} maps to {biz_line_crm}, "
                f"CRM record says {job['service_line']}"))
        if b["status"] != job["status"]:
            out.append(mismatch(
                "status_drift", b["job_id"],
                f"business status {b['status']} != CRM status {job['status']}"))
    for j in crm_jobs:
        if j["job_id"] not in biz_by_id:
            out.append(mismatch("missing_in_business", j["job_id"],
                                "CRM job has no business record"))
    booked_slots: dict[str, str] = {}
    for j in crm_jobs:
        if j["status"] != "booked":
            continue
        if j["slot_id"] in booked_slots:
            out.append(mismatch(
                "slot_double_booked", j["slot_id"],
                f"jobs {booked_slots[j['slot_id']]} and {j['job_id']} "
                "both booked on this slot"))
        booked_slots[j["slot_id"]] = j["job_id"]
    return out
