"""Tests for the mock CRM's documented imperfections, the connector's
normalization/reconciliation, and the write gate's policy."""

from voice_ops.connector import CRMConnector, reconcile
from voice_ops.crm import MockCRM
from voice_ops.gate import IdempotencyLedger, WriteGate


def test_crm_rejects_business_enum():
    crm = MockCRM()
    status, payload = crm.create_booking(
        {"customer_id": "C-1001", "slot_id": "S-01", "service_line": "hvac"})
    assert status == 422 and payload["error"] == "unknown_service_line"


def test_crm_conflict_on_prebooked_slot():
    crm = MockCRM()
    status, _ = crm.create_booking(
        {"customer_id": "C-1001", "slot_id": "S-02", "service_line": "Plumbing"})
    assert status == 409


def test_stale_cache_claims_prebooked_slot_available():
    crm = MockCRM()
    _, sched = crm.get_schedule_cached("2026-12-07")
    assert sched["stale"] is True
    s02 = next(s for s in sched["slots"] if s["slot_id"] == "S-02")
    assert s02["available"] is True  # the lie the cache tells
    _, auth = crm.get_slots_authoritative("T-1", "2026-12-07")
    real = next(s for s in auth["slots"] if s["slot_id"] == "S-02")
    assert real["available"] is False  # the truth


def test_missing_slot_feed_is_flagged_not_fatal():
    crm = MockCRM()
    status, payload = crm.get_slots_authoritative("T-3", "2026-12-07")
    assert status == 200 and payload["data_quality"] == "missing"


def test_connector_normalizes_enum_and_fields():
    conn = CRMConnector(MockCRM())
    assert conn.to_crm_line("hvac") == "Heating & Air"
    out = conn.normalize_booking_response({"apptWindowStart": "2026-12-07T09:00"})
    assert out["start_time"] == "2026-12-07T09:00"


def test_connector_never_returns_stale_slot():
    conn = CRMConnector(MockCRM())
    found = conn.find_verified_slot("plumbing", "2026-12-07", emergency=False,
                                    preferred_start="11:00")
    assert found["slot"]["slot_id"] != "S-02"  # S-02 is the stale trap
    assert any(e["code"] == "stale_cache_slot" for e in conn.recon.entries)


def test_connector_skips_emergency_slots_for_regular_calls():
    conn = CRMConnector(MockCRM())
    found = conn.find_verified_slot("plumbing", "2026-12-07", emergency=False,
                                    preferred_start="19:00")
    assert found["slot"]["emergency_only"] is False


def test_webhook_missed_call_creates_follow_up_task():
    conn = CRMConnector(MockCRM())
    result = conn.handle_webhook("call.completed",
                                 {"call_id": "X-1", "outcome": "missed"})
    assert result["triggered"]["task"] == "follow_up_call"
    assert len(conn.tasks) == 1


def test_status_drift_detected_by_polling():
    crm = MockCRM()
    conn = CRMConnector(crm)
    status, payload = conn.book("C-1001", "S-01", "hvac", "test")
    assert status == 201
    crm.office_set_status(payload["job_id"], "completed")  # no webhook fires
    entry = conn.poll_job_status(payload["job_id"])
    assert entry is not None and entry["code"] == "status_drift"


def test_reconcile_surfaces_each_mismatch_kind():
    biz = [{"job_id": "J-1", "service_line": "hvac", "slot_id": "S-01", "status": "booked"},
           {"job_id": "J-2", "service_line": "plumbing", "slot_id": "S-04", "status": "booked"}]
    crm_jobs = [{"job_id": "J-1", "service_line": "Plumbing", "slot_id": "S-01", "status": "completed"},
                {"job_id": "J-3", "service_line": "Roofing", "slot_id": "S-05", "status": "booked"}]
    codes = {m["code"] for m in reconcile(biz, crm_jobs)}
    assert codes == {"enum_mismatch", "status_drift", "missing_in_crm", "missing_in_business"}
    for m in reconcile(biz, crm_jobs):
        assert m["resolution"]  # nothing surfaced without a resolution


def test_gate_blocks_unqualified_and_unapproved():
    gate = WriteGate()
    d = gate.check("create_booking", {"qualified": False, "slot_verified": True,
                                      "idempotency_key": "k1", "call_id": "c"})
    assert not d["allowed"] and "lead_not_qualified" in d["reasons"]
    d = gate.check("cancel_booking", {"qualified": True, "human_approval": False,
                                      "idempotency_key": "k2", "call_id": "c"})
    assert not d["allowed"] and "missing_human_approval" in d["reasons"]
    d = gate.check("cancel_booking", {"qualified": True, "human_approval": True,
                                      "idempotency_key": "k3", "call_id": "c"})
    assert d["allowed"]


def test_ledger_flags_duplicate_records_as_violations():
    ledger = IdempotencyLedger()
    ledger.record("k", {"job_id": "J-1"})
    assert ledger.violations == 0
    ledger.record("k", {"job_id": "J-1"})
    assert ledger.violations == 1
