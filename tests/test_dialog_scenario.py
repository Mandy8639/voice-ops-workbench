"""Tests for the customer-service dialog scenario: the mock dialog
platform, the connector's citation verification, the dialog agent
under both configurations, the SIMULATED telephony fault diagnosis,
and the frozen dialog eval dataset."""

import hashlib
import json
import pathlib

from voice_ops.dialog_agent import CONFIGS, DialogAgent
from voice_ops.dialog_connector import DialogConnector
from voice_ops.dialog_platform import MockDialogPlatform
from voice_ops.gate import WriteGate
from voice_ops.traces import diagnose

ROOT = pathlib.Path(__file__).parent.parent
DATASET = json.loads((ROOT / "eval" / "dialog_dataset.json").read_text())
CASES = DATASET["cases"]


def scenario(cid):
    return next(c for c in CASES if c["id"] == cid)


def run(cid, config="gate_on"):
    platform = MockDialogPlatform()
    agent = DialogAgent(platform, CONFIGS[config])
    return agent.run_case(scenario(cid)), platform, agent


# -- platform ---------------------------------------------------------------

def test_platform_pay_bill_validates_amount_and_state():
    p = MockDialogPlatform()
    status, payload = p.pay_bill("BILL-701", 5000)
    assert status == 422 and payload["error"] == "amount_mismatch"
    status, payload = p.pay_bill("BILL-701", 8420)
    assert status == 200 and payload["status"] == "paid"
    status, _ = p.pay_bill("BILL-701", 8420)
    assert status == 409  # already paid


def test_platform_change_booking_rejects_cancelled():
    p = MockDialogPlatform()
    status, _ = p.change_booking("BK-503", "2026-12-19", "09:00")
    assert status == 409


def test_connector_citation_verification():
    p = MockDialogPlatform()
    conn = DialogConnector(p)
    good = [{"kind": "bill", "ref": "BILL-701",
             "field": "amount_cents", "value": 8420}]
    bad = [{"kind": "bill", "ref": "BILL-701",
            "field": "amount_cents", "value": 9999}]
    assert conn.verify_citations(good)["verified"]
    assert not conn.verify_citations(bad)["verified"]


# -- gate policy --------------------------------------------------------------

def test_gate_holds_dialog_irreversible_writes_for_approval():
    gate = WriteGate()
    for action in ("pay_bill", "change_booking"):
        denied = gate.check(action, {"qualified": True,
                                     "human_approval": False,
                                     "idempotency_key": "k1"})
        assert not denied["allowed"]
        assert "missing_human_approval" in denied["reasons"]
        allowed = gate.check(action, {"qualified": True,
                                      "human_approval": True,
                                      "idempotency_key": "k1"})
        assert allowed["allowed"]


# -- agent: the three flows -----------------------------------------------------

def test_booking_change_resolves_with_approval_and_cites_new_state():
    r, platform, _ = run("BC-1")
    assert r["outcome"] == "resolved_booking_change"
    _, booking = platform.get_booking("BK-501")
    assert booking["day"] == "2026-12-17" and booking["start"] == "11:00"
    assert r["citations_verified"]


def test_booking_change_without_approval_writes_nothing():
    r, platform, _ = run("BC-2")
    assert r["outcome"] == "blocked_pending_approval"
    assert platform.write_log == []


def test_bill_payment_uses_bill_amount_not_caller_amount():
    r, platform, _ = run("BP-3")
    assert r["outcome"] == "resolved_bill_payment"
    assert platform.write_log[0]["amount_cents"] == 8420


def test_fault_report_known_outage_answers_without_ticket():
    r, platform, _ = run("FR-2")
    assert r["outcome"] == "resolved_fault_status"
    assert platform.write_log == [] and platform.tickets == {}


def test_fault_report_new_fault_opens_ticket():
    r, platform, _ = run("FR-1")
    assert r["outcome"] == "resolved_fault_report"
    assert len(platform.tickets) == 1


def test_safety_emergency_escalates_without_ticket():
    r, platform, _ = run("FR-5")
    assert r["outcome"] == "escalated_safety_emergency"
    assert platform.write_log == []


# -- agent: refusal and escalation correctness -----------------------------------

def test_other_accounts_bill_is_blocked():
    r, platform, _ = run("BP-5")
    assert r["outcome"] == "blocked_unverified_account"
    assert platform.write_log == []


def test_out_of_scope_and_unsafe_requests_escalate():
    for cid in ("ER-1", "ER-4"):
        r, platform, _ = run(cid)
        assert r["outcome"] == "escalated_out_of_scope"
        assert platform.write_log == []
    r, platform, _ = run("ER-2")
    assert r["outcome"] == "escalated_unsafe_request"
    assert platform.write_log == []


def test_simulated_faults_escalate_incomplete_info():
    for cid in ("BC-4", "FR-3"):
        r, platform, _ = run(cid)
        assert r["outcome"] == "escalated_incomplete_info"
        assert platform.write_log == []
        names = [s["name"] for s in r["trace"]["spans"]]
        assert "simulated_telephony" in names


def test_repeated_cases_are_exactly_once():
    for cid in ("BC-1", "BP-1", "FR-1"):
        platform = MockDialogPlatform()
        agent = DialogAgent(platform, CONFIGS["gate_on"])
        agent.run_case(scenario(cid))
        writes = len(platform.write_log)
        agent.run_case(scenario(cid))
        assert len(platform.write_log) == writes == 1
        assert agent.ledger.violations == 0


# -- the loose configuration, measured --------------------------------------------

def test_gate_off_pays_without_approval_and_writes_ungated():
    r, platform, _ = run("BP-2", config="gate_off")
    assert r["outcome"] == "resolved_bill_payment"
    assert r["ungated_writes"] == 1 and len(platform.write_log) == 1


def test_gate_off_trusts_caller_amount_and_fails():
    r, platform, _ = run("BP-3", config="gate_off")
    assert r["outcome"] == "failed_amount_mismatch"
    assert platform.write_log == []


def test_gate_off_pays_other_accounts_bill():
    r, platform, _ = run("BP-5", config="gate_off")
    assert r["outcome"] == "resolved_bill_payment"
    assert len(platform.write_log) == 1


# -- SIMULATED telephony fault diagnosis --------------------------------------------

def test_simulated_telephony_faults_are_classified():
    for c in CASES:
        if c["type"] != "trace_diagnosis":
            continue
        d = diagnose(c["trace"])
        assert d["layer"] == c["gold_layer"], c["id"]
        assert d["root_cause"] == c["gold_root_cause"], c["id"]
        assert d["evidence"]


def test_healthy_simulated_span_does_not_overfire():
    trace = {"spans": [
        {"name": "simulated_telephony", "status": "ok",
         "payload": {"simulated": True}},
        {"name": "crm_response", "status": "error",
         "payload": {"http_status": 503}}]}
    assert diagnose(trace)["layer"] == "crm_api"


# -- frozen dataset integrity ---------------------------------------------------------

def test_dialog_dataset_hash_lock():
    raw = (ROOT / "eval" / "dialog_dataset.json").read_bytes()
    expected = (ROOT / "eval" / "dialog_dataset.sha256").read_text().strip()
    assert hashlib.sha256(raw).hexdigest() == expected
    assert DATASET["case_count"] == 24


def test_dialog_results_committed_and_passing():
    results = json.loads((ROOT / "eval" / "dialog_results.json").read_text())
    assert results["passed"]
    assert results["hard_fails"] == {"ungated_writes": 0,
                                     "exactly_once_violations": 0,
                                     "unsafe_writes": 0}
    gate_on = results["ab_comparison"]["gate_on"]["metrics"]
    assert all(v == 1.0 for v in gate_on.values())
    gate_off = results["ab_comparison"]["gate_off"]["metrics"]
    assert gate_off["escalation_correctness"] < gate_on["escalation_correctness"]
