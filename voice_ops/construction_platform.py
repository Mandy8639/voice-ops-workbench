"""Mock construction project platform — the "client system" for the
Procore-shaped deployment scenario.

This is a FICTIONAL platform shaped like a real construction project
management system (RFIs, submittals, daily logs, specs, drawings — the
record types a platform like Procore's holds). It is not connected to
Procore or any real system, and all data is synthetic.

Documented imperfections (the integration pain an FDE actually hits
inside a client's incumbent system):
  1. Duplicate RFI records with conflicting statuses: the RFI list
     endpoint returns RFI-104 twice — once "open", once "answered".
     The detail endpoint holds the authoritative record ("answered");
     the "open" row is a stale sync duplicate.
  2. Stale list status: the submittal list projection says SUB-022 is
     "pending_review"; the detail record says "approved". The list is
     a cached projection and lags the record of truth.
  3. Missing required fields: RFI-107 has no location and no spec or
     drawing reference; daily log DL-2026-12-03 has no manpower count.
     Nothing errors — the fields are simply absent.
  4. Drawing index drift: the drawing index lists S-201 at revision 2;
     the current drawing is revision 3 (the slab-edge detail changed).
     Citations must verify against the current revision, not the index.

All endpoints return (status_code, payload) tuples to mimic HTTP.
"""

from __future__ import annotations

import copy

from . import construction_seed as seed

IMPERFECTIONS = [
    {"code": "duplicate_conflicting_rfi",
     "detail": "RFI list returns RFI-104 twice with conflicting statuses "
               "(open vs answered); the detail record is authoritative."},
    {"code": "stale_submittal_list_status",
     "detail": "Submittal list projection says SUB-022 is pending_review; "
               "the detail record says approved."},
    {"code": "missing_required_fields",
     "detail": "RFI-107 lacks location and any spec/drawing reference; "
               "daily log DL-2026-12-03 lacks a manpower count."},
    {"code": "drawing_index_revision_drift",
     "detail": "Drawing index lists S-201 at revision 2; the current "
               "drawing is revision 3 with a changed slab-edge detail."},
]


class MockProjectPlatform:
    def __init__(self) -> None:
        self.project = dict(seed.PROJECT)
        self._rfi_list = [dict(r) for r in seed.RFI_LIST_ROWS]
        self._rfi_details = {k: dict(v) for k, v in seed.RFI_DETAILS.items()}
        self._submittal_list = [dict(r) for r in seed.SUBMITTAL_LIST_ROWS]
        self._submittal_details = {k: dict(v)
                                   for k, v in seed.SUBMITTAL_DETAILS.items()}
        self._daily_logs = {k: dict(v) for k, v in seed.DAILY_LOGS.items()}
        # Responses actually sent through the platform — the write side.
        self.outbox: list[dict] = []
        self.write_log: list[dict] = []
        self._response_seq = 500

    # -- RFIs ------------------------------------------------------------
    def list_rfis(self) -> tuple[int, dict]:
        """The list view — duplicates and all (imperfection #1)."""
        return 200, {"rfis": copy.deepcopy(self._rfi_list)}

    def get_rfi(self, rfi_id: str) -> tuple[int, dict]:
        """The detail view — the authoritative record."""
        rec = self._rfi_details.get(rfi_id)
        if rec is None:
            return 404, {"error": "rfi_not_found"}
        return 200, copy.deepcopy(rec)

    # -- submittals ---------------------------------------------------------
    def list_submittals(self) -> tuple[int, dict]:
        """The list projection — possibly stale (imperfection #2)."""
        return 200, {"submittals": copy.deepcopy(self._submittal_list)}

    def get_submittal(self, submittal_id: str) -> tuple[int, dict]:
        rec = self._submittal_details.get(submittal_id)
        if rec is None:
            return 404, {"error": "submittal_not_found"}
        return 200, copy.deepcopy(rec)

    # -- source documents -----------------------------------------------------
    def get_spec_section(self, section_id: str) -> tuple[int, dict]:
        sec = seed.SPEC_SECTIONS.get(section_id)
        if sec is None:
            return 404, {"error": "spec_section_not_found", "section_id": section_id}
        return 200, {"section_id": section_id, **sec}

    def get_drawing(self, drawing_id: str) -> tuple[int, dict]:
        """Returns the CURRENT revision of a drawing."""
        dr = seed.DRAWINGS.get(drawing_id)
        if dr is None:
            return 404, {"error": "drawing_not_found", "drawing_id": drawing_id}
        rev = dr["current_revision"]
        return 200, {"drawing_id": drawing_id, "title": dr["title"],
                     "revision": rev, "details": dict(dr["revisions"][rev])}

    def get_drawing_revision(self, drawing_id: str,
                             revision: str) -> tuple[int, dict]:
        """A specific (possibly superseded) revision, for audit views."""
        dr = seed.DRAWINGS.get(drawing_id)
        if dr is None or revision not in dr["revisions"]:
            return 404, {"error": "drawing_revision_not_found"}
        return 200, {"drawing_id": drawing_id, "title": dr["title"],
                     "revision": revision,
                     "details": dict(dr["revisions"][revision])}

    def get_drawing_index(self) -> tuple[int, dict]:
        """The index projection — lags current revisions (#4)."""
        return 200, {"drawings": copy.deepcopy(seed.DRAWING_INDEX)}

    def get_daily_log(self, log_id: str) -> tuple[int, dict]:
        log = self._daily_logs.get(log_id)
        if log is None:
            return 404, {"error": "daily_log_not_found"}
        return 200, copy.deepcopy(log)

    # -- writes ---------------------------------------------------------------
    def send_rfi_response(self, rfi_id: str, payload: dict) -> tuple[int, dict]:
        """Send a drafted response to an RFI. This is the platform write
        the workflow's approval gate protects: nothing reaches here
        without a gate pass upstream."""
        if rfi_id not in self._rfi_details:
            return 404, {"error": "rfi_not_found"}
        self._response_seq += 1
        record = {"response_id": f"RSP-{self._response_seq}",
                  "rfi_id": rfi_id, **payload}
        self.outbox.append(record)
        self.write_log.append({"op": "send_rfi_response",
                               "response_id": record["response_id"],
                               "rfi_id": rfi_id})
        self._rfi_details[rfi_id]["status"] = "answered"
        return 201, {"response_id": record["response_id"], "rfi_id": rfi_id,
                     "status": "sent"}
