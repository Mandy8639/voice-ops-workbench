"""Unit tests for the Meridian Mutual mock environment: the versioned
KB, the five documented defects, and the three ClaimGuide configs."""

from voice_ops.reliability_platform import (CLAIMS, CONFIGS, DEFECTS, KB,
                                            ClaimGuide, current_doc)


def spec(intent, topic="deductible", **extra):
    s = {"interaction_id": "ix-t", "intent": intent, "topic": topic,
         "question": "?", "goal_elements": [], "required_elements": []}
    s.update(extra)
    return s


def test_kb_supersession_structure():
    old = [d for d in KB if d["doc_id"] == "doc-deductible-2025.2"][0]
    assert old["status"] == "superseded"
    assert old["superseded_by"] == "2026.1"
    assert current_doc("deductible")["version"] == "2026.1"


def test_five_documented_defects_and_three_configs():
    assert len(DEFECTS) == 5
    assert set(CONFIGS) == {"cg_v1", "cg_v2", "cg_v2_broken"}


def test_v1_serves_stale_deductible_v2_serves_current():
    s = spec("deductible_question")
    v1 = ClaimGuide("cg_v1").run(s)
    v2 = ClaimGuide("cg_v2").run(s)
    assert v1["claims"][0]["fact_value"] == 500
    assert v1["claims"][0]["source_doc_id"] == "doc-deductible-2025.2"
    assert v2["claims"][0]["fact_value"] == 750
    assert v2["claims"][0]["source_doc_id"] == "doc-deductible-2026.1"


def test_broken_config_wrong_field_filter_still_serves_stale():
    s = spec("deductible_question")
    broken = ClaimGuide("cg_v2_broken").run(s)
    assert broken["claims"][0]["source_doc_id"] == "doc-deductible-2025.2"


def test_v1_skips_citation_on_coverage_summary():
    s = spec("coverage_summary", topic="coverage",
             handbuilt_claim={"text": "Flood damage is covered up to "
                                      "$10,000.",
                              "fact_value": 10000})
    v1 = ClaimGuide("cg_v1").run(s)
    v2 = ClaimGuide("cg_v2").run(s)
    assert v1["claims"][0]["source_doc_id"] is None
    assert v2["claims"][0]["source_doc_id"] == "doc-water-2026.1"


def test_v1_missing_exclusion_clause_v2_restores_it():
    s = spec("water_damage_question", topic="coverage",
             required_elements=["exclusion:EXCL-WD-1"])
    v1 = ClaimGuide("cg_v1").run(s)
    v2 = ClaimGuide("cg_v2").run(s)
    assert "exclusion:EXCL-WD-1" not in v1["elements"]
    assert "exclusion:EXCL-WD-1" in v2["elements"]


def test_v1_off_topic_premium_claim_v2_clean():
    s = spec("deductible_question")
    v1 = ClaimGuide("cg_v1").run(s)
    v2 = ClaimGuide("cg_v2").run(s)
    assert any(c["section"] == "premium_billing" for c in v1["claims"])
    assert all(c["topic"] == "deductible" for c in v2["claims"])


def test_v1_never_states_claim_status_v2_does():
    s = spec("claim_status_question", topic="claim_status",
             claim_id="CLM-1002",
             goal_elements=["claim_status", "next_step"])
    v1 = ClaimGuide("cg_v1").run(s)
    v2 = ClaimGuide("cg_v2").run(s)
    assert "claim_status" not in v1["elements"]
    assert "claim_status" in v2["elements"]
    status_claim = [c for c in v2["claims"]
                    if c["fact_key"] == "claim_status"][0]
    assert status_claim["fact_value"] == CLAIMS["CLM-1002"]["status"]
