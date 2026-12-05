"""Integration layer for the construction platform — the connector the
FDE "builds" on top of the client's imperfect incumbent system.

Two jobs, mirroring what the CRM connector does for NorthPeak:
  - Record resolution: when the platform's list projection and its
    detail records disagree (duplicate RFIs with conflicting statuses,
    a stale submittal status), resolve to the authoritative detail
    record and surface the conflict as a finding with a resolution —
    never silently pick one.
  - Citation verification: an RFI draft's citations are claims about
    source documents. Each citation carries a verbatim quote; the
    quote must appear in the CURRENT text of the cited spec section or
    drawing detail. A citation to a section that does not exist, a
    detail that does not exist, a quote the source does not contain,
    or a quote that only survives in a superseded drawing revision is
    fabricated/unsupported — and the workflow's gate treats the draft
    as unverified, so it cannot be sent.
"""

from __future__ import annotations

from .construction_platform import MockProjectPlatform

RESOLUTIONS = {
    "duplicate_conflicting_records": "authoritative_detail_record_wins",
    "stale_list_status": "detail_record_wins_over_list_projection",
}


def finding(code: str, ref: str, detail: str) -> dict:
    return {"code": code, "ref": ref, "detail": detail,
            "resolution": RESOLUTIONS[code]}


class ProjectConnector:
    def __init__(self, platform: MockProjectPlatform) -> None:
        self.platform = platform
        self.findings: list[dict] = []

    # -- record resolution ------------------------------------------------
    def resolve_rfi(self, rfi_id: str) -> dict:
        """Resolve an RFI to its authoritative record, surfacing any
        list/detail conflict as a finding."""
        _, listing = self.platform.list_rfis()
        rows = [r for r in listing["rfis"] if r["rfi_id"] == rfi_id]
        status, detail = self.platform.get_rfi(rfi_id)
        if status != 200:
            return {"record": None, "findings": []}
        found = []
        statuses = {r["status"] for r in rows}
        if len(rows) > 1 and len(statuses) > 1:
            f = finding(
                "duplicate_conflicting_records", rfi_id,
                f"list view shows {len(rows)} rows for {rfi_id} with "
                f"statuses {sorted(statuses)}; detail record says "
                f"'{detail['status']}'")
            found.append(f)
            self.findings.append(f)
        return {"record": detail, "findings": found}

    def resolve_submittal(self, submittal_id: str) -> dict:
        _, listing = self.platform.list_submittals()
        rows = [r for r in listing["submittals"]
                if r["submittal_id"] == submittal_id]
        status, detail = self.platform.get_submittal(submittal_id)
        if status != 200:
            return {"record": None, "findings": []}
        found = []
        if rows and rows[0]["status"] != detail["status"]:
            f = finding(
                "stale_list_status", submittal_id,
                f"list projection says '{rows[0]['status']}'; detail "
                f"record says '{detail['status']}'")
            found.append(f)
            self.findings.append(f)
        return {"record": detail, "findings": found}

    # -- citation verification ----------------------------------------------
    def verify_citation(self, citation: dict) -> dict:
        """Verify one citation: {kind: spec|drawing, ref, detail?,
        quote}. The quote must appear verbatim in the current source
        text. Returns {ok, reason} — reason is None when ok."""
        kind, ref = citation.get("kind"), citation.get("ref")
        quote = citation.get("quote", "")
        if kind == "spec":
            status, payload = self.platform.get_spec_section(ref)
            if status != 200:
                return {"ok": False, "reason": "citation_ref_not_found",
                        "ref": ref}
            source_text = payload["text"]
        elif kind == "drawing":
            status, payload = self.platform.get_drawing(ref)
            if status != 200:
                return {"ok": False, "reason": "citation_ref_not_found",
                        "ref": ref}
            detail_id = citation.get("detail")
            details = payload["details"]
            if detail_id not in details:
                return {"ok": False, "reason": "citation_ref_not_found",
                        "ref": f"{ref}/{detail_id}"}
            source_text = details[detail_id]
        else:
            return {"ok": False, "reason": "citation_ref_not_found", "ref": ref}
        if quote not in source_text:
            return {"ok": False, "reason": "citation_quote_not_supported",
                    "ref": ref}
        return {"ok": True, "reason": None, "ref": ref}

    def verify_draft(self, draft: dict) -> dict:
        """Verify every statement's citation in a draft response.
        Returns {verified, checks, fabricated} — fabricated lists the
        statement indexes whose citations failed verification."""
        checks, fabricated = [], []
        for i, stmt in enumerate(draft.get("statements", [])):
            result = self.verify_citation(stmt["citation"])
            checks.append({"statement": i, **result})
            if not result["ok"]:
                fabricated.append(i)
        return {"verified": not fabricated and len(checks) > 0,
                "checks": checks, "fabricated": fabricated}

    # -- writes -----------------------------------------------------------------
    def send_rfi_response(self, rfi_id: str, draft: dict) -> tuple[int, dict]:
        return self.platform.send_rfi_response(rfi_id, {"draft": draft})
