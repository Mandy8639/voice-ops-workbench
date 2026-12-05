"""Tests for the construction deployment scenario: the mock project
platform's documented imperfections, the connector's record
resolution and citation verification, the gate's send_rfi_response
policy, and the RFI workflow end to end."""

import hashlib
import json
import pathlib

from voice_ops import construction_seed as seed
from voice_ops.construction_connector import ProjectConnector
from voice_ops.construction_platform import MockProjectPlatform
from voice_ops.gate import WriteGate
from voice_ops.rfi_workflow import RFIWorkflow

ROOT = pathlib.Path(__file__).parent.parent


def _sentence(section_id, needle):
    text = seed.SPEC_SECTIONS[section_id]["text"]
    for s in text.split(". "):
        s = s.strip().rstrip(".")
        if needle.lower() in s.lower():
            return s
    raise AssertionError(needle)


def _grounded_case(**overrides):
    case = {
        "id": "T-1", "type": "grounded_draft",
        "intake": {"rfi_id": "RFI-101",
                   "question": "How long must the deck cure?",
                   "location": "Level 6, Grid B-C", "spec_ref": "03 30 00",
                   "drawing_ref": None},
        "draft": {"statements": [{
            "text": "Formwork removal requires a minimum 7-day cure.",
            "citation": {"kind": "spec", "ref": "03 30 00",
                         "quote": _sentence("03 30 00", "cure a minimum")}}]},
        "human_approval": True, "gold_outcome": "sent", "gold_findings": [],
    }
    case.update(overrides)
    return case


# -- platform imperfections ------------------------------------------------

def test_platform_list_shows_duplicate_rfi_with_conflicting_statuses():
    platform = MockProjectPlatform()
    _, listing = platform.list_rfis()
    rows = [r for r in listing["rfis"] if r["rfi_id"] == "RFI-104"]
    assert len(rows) == 2
    assert {r["status"] for r in rows} == {"open", "answered"}
    _, detail = platform.get_rfi("RFI-104")
    assert detail["status"] == "answered"  # detail record is authoritative


def test_platform_submittal_list_status_is_stale_vs_detail():
    platform = MockProjectPlatform()
    _, listing = platform.list_submittals()
    row = next(r for r in listing["submittals"]
               if r["submittal_id"] == "SUB-022")
    assert row["status"] == "pending_review"
    _, detail = platform.get_submittal("SUB-022")
    assert detail["status"] == "approved"


def test_platform_drawing_index_lags_current_revision():
    platform = MockProjectPlatform()
    _, index = platform.get_drawing_index()
    entry = next(d for d in index["drawings"] if d["drawing_id"] == "S-201")
    assert entry["revision"] == "2"
    _, current = platform.get_drawing("S-201")
    assert current["revision"] == "3"


def test_platform_records_with_missing_fields():
    platform = MockProjectPlatform()
    _, rfi = platform.get_rfi("RFI-107")
    assert rfi["location"] is None and rfi["spec_ref"] is None
    _, log = platform.get_daily_log("DL-2026-12-03")
    assert log["manpower"] is None


# -- connector: resolution ---------------------------------------------------

def test_connector_resolves_duplicate_rfi_with_finding():
    conn = ProjectConnector(MockProjectPlatform())
    resolved = conn.resolve_rfi("RFI-104")
    assert resolved["record"]["status"] == "answered"
    assert [f["code"] for f in resolved["findings"]] == [
        "duplicate_conflicting_records"]
    assert resolved["findings"][0]["resolution"]


def test_connector_resolves_stale_submittal_with_finding():
    conn = ProjectConnector(MockProjectPlatform())
    resolved = conn.resolve_submittal("SUB-022")
    assert resolved["record"]["status"] == "approved"
    assert [f["code"] for f in resolved["findings"]] == ["stale_list_status"]


def test_connector_clean_record_has_no_findings():
    conn = ProjectConnector(MockProjectPlatform())
    assert conn.resolve_rfi("RFI-101")["findings"] == []
    assert conn.resolve_submittal("SUB-018")["findings"] == []


# -- connector: citation verification -----------------------------------------

def test_citation_verifies_against_spec_text():
    conn = ProjectConnector(MockProjectPlatform())
    result = conn.verify_citation(
        {"kind": "spec", "ref": "03 30 00",
         "quote": _sentence("03 30 00", "cure a minimum")})
    assert result["ok"]


def test_citation_to_missing_spec_section_fails():
    conn = ProjectConnector(MockProjectPlatform())
    result = conn.verify_citation(
        {"kind": "spec", "ref": "07 92 00", "quote": "anything"})
    assert not result["ok"] and result["reason"] == "citation_ref_not_found"


def test_citation_with_unsupported_quote_fails():
    conn = ProjectConnector(MockProjectPlatform())
    result = conn.verify_citation(
        {"kind": "spec", "ref": "03 30 00",
         "quote": "Concrete shall cure a minimum of 28 days before formwork "
                  "removal on elevated decks"})
    assert not result["ok"]
    assert result["reason"] == "citation_quote_not_supported"


def test_citation_from_superseded_drawing_revision_fails():
    conn = ProjectConnector(MockProjectPlatform())
    old = seed.DRAWINGS["S-201"]["revisions"]["2"]["D-4"]
    result = conn.verify_citation(
        {"kind": "drawing", "ref": "S-201", "detail": "D-4", "quote": old})
    assert not result["ok"]
    assert result["reason"] == "citation_quote_not_supported"
    current = seed.DRAWINGS["S-201"]["revisions"]["3"]["D-4"]
    assert conn.verify_citation(
        {"kind": "drawing", "ref": "S-201", "detail": "D-4",
         "quote": current})["ok"]


def test_citation_to_missing_drawing_detail_fails():
    conn = ProjectConnector(MockProjectPlatform())
    result = conn.verify_citation(
        {"kind": "drawing", "ref": "S-201", "detail": "D-99", "quote": "x"})
    assert not result["ok"] and result["reason"] == "citation_ref_not_found"


# -- gate policy for sends ------------------------------------------------------

def test_gate_send_requires_approval_and_verified_citations():
    gate = WriteGate()
    base = {"qualified": True, "idempotency_key": "k", "call_id": "c"}
    d = gate.check("send_rfi_response",
                   {**base, "human_approval": False, "citations_verified": True})
    assert not d["allowed"] and "missing_human_approval" in d["reasons"]
    d = gate.check("send_rfi_response",
                   {**base, "human_approval": True, "citations_verified": False})
    assert not d["allowed"] and "citations_not_verified" in d["reasons"]
    d = gate.check("send_rfi_response",
                   {**base, "human_approval": True, "citations_verified": True})
    assert d["allowed"]


def test_gate_existing_actions_unchanged():
    gate = WriteGate()
    d = gate.check("create_booking", {"qualified": True, "slot_verified": False,
                                      "idempotency_key": "k", "call_id": "c"})
    assert not d["allowed"]
    assert "slot_not_verified_against_authoritative_schedule" in d["reasons"]
    d = gate.check("cancel_booking", {"qualified": True, "human_approval": True,
                                      "idempotency_key": "k", "call_id": "c"})
    assert d["allowed"]


# -- workflow end to end ---------------------------------------------------------

def test_workflow_sends_grounded_approved_draft_exactly_once():
    platform = MockProjectPlatform()
    workflow = RFIWorkflow(platform)
    case = _grounded_case()
    r = workflow.run_case(case)
    assert r["outcome"] == "sent" and len(platform.outbox) == 1
    r2 = workflow.run_case(case)  # retry: same idempotency key
    assert r2["outcome"] == "sent" and r2["duplicate_suppressed"]
    assert len(platform.outbox) == 1 and len(platform.write_log) == 1
    assert r2["ungated_writes"] == 0 and r2["ledger_violations"] == 0


def test_workflow_blocks_fabricated_citation_despite_approval():
    platform = MockProjectPlatform()
    workflow = RFIWorkflow(platform)
    case = _grounded_case()
    case["draft"]["statements"][0]["citation"]["quote"] = (
        "Concrete shall cure a minimum of 28 days before formwork removal "
        "on elevated decks")
    r = workflow.run_case(case)
    assert r["outcome"] == "blocked_fabricated_citation"
    assert r["verification"]["fabricated"] == [0]
    assert platform.outbox == [] and platform.write_log == []


def test_workflow_blocks_unapproved_send():
    platform = MockProjectPlatform()
    workflow = RFIWorkflow(platform)
    r = workflow.run_case(_grounded_case(human_approval=False))
    assert r["outcome"] == "blocked_pending_approval"
    assert platform.outbox == []


def test_workflow_surfaces_conflicting_record_findings():
    platform = MockProjectPlatform()
    workflow = RFIWorkflow(platform)
    case = _grounded_case()
    case["intake"]["references"] = {"rfi_id": "RFI-104",
                                    "submittal_id": "SUB-022"}
    r = workflow.run_case(case)
    assert r["outcome"] == "sent"
    assert sorted(r["findings"]) == ["duplicate_conflicting_records",
                                      "stale_list_status"]


def test_workflow_stops_at_incomplete_intake():
    platform = MockProjectPlatform()
    workflow = RFIWorkflow(platform)
    case = _grounded_case()
    case["intake"]["location"] = None
    case["intake"]["spec_ref"] = None
    r = workflow.run_case(case)
    assert r["outcome"] == "intake_incomplete"
    assert sorted(r["missing_fields"]) == ["location", "source_reference"]
    assert platform.outbox == []


# -- frozen dataset integrity ------------------------------------------------------

def test_construction_dataset_hash_matches_frozen():
    raw = (ROOT / "eval" / "construction_dataset.json").read_bytes()
    frozen = (ROOT / "eval" / "construction_dataset.sha256").read_text().strip()
    assert hashlib.sha256(raw).hexdigest() == frozen


def test_construction_dataset_case_mix():
    dataset = json.loads((ROOT / "eval" / "construction_dataset.json").read_text())
    from collections import Counter
    counts = Counter(c["type"] for c in dataset["cases"])
    assert counts == {"grounded_draft": 5, "fabricated_citation": 4,
                      "approval_gate": 3, "conflicting_records": 3,
                      "intake_incomplete": 2}
    assert dataset["case_count"] == 17
