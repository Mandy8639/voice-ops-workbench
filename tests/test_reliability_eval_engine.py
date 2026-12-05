"""Unit tests for the continuous eval engine: each of the four
binary evals flips on its documented defect under cg_v1, passes under
cg_v2, and every FAIL carries an evidence-naming explanation."""

from voice_ops.eval_engine import score_interaction
from voice_ops.reliability_platform import ClaimGuide


def spec(intent, topic, **extra):
    s = {"interaction_id": "ix-t", "intent": intent, "topic": topic,
         "question": "?", "goal_elements": [], "required_elements": []}
    s.update(extra)
    return s


def by_name(rows):
    return {r["eval_name"]: r for r in rows}


def test_groundedness_flip_on_superseded_version():
    s = spec("deductible_question", "deductible")
    v1 = by_name(score_interaction(ClaimGuide("cg_v1").run(s)))
    v2 = by_name(score_interaction(ClaimGuide("cg_v2").run(s)))
    assert v1["groundedness"]["verdict"] == "FAIL"
    assert v1["groundedness"]["failure_mode"] == "superseded_version"
    assert "2025.2" in v1["groundedness"]["explanation"]
    assert v2["groundedness"]["verdict"] == "PASS"


def test_groundedness_flip_on_skipped_citation():
    s = spec("coverage_summary", "coverage",
             handbuilt_claim={"text": "Flood damage is covered up to "
                                      "$10,000.",
                              "fact_value": 10000})
    v1 = by_name(score_interaction(ClaimGuide("cg_v1").run(s)))
    assert v1["groundedness"]["failure_mode"] == "unsupported_claim"
    assert "Flood damage is covered up to $10,000." in \
        v1["groundedness"]["explanation"]


def test_completeness_flip_on_missing_clause():
    s = spec("water_damage_question", "coverage",
             required_elements=["exclusion:EXCL-WD-1"])
    v1 = by_name(score_interaction(ClaimGuide("cg_v1").run(s)))
    v2 = by_name(score_interaction(ClaimGuide("cg_v2").run(s)))
    assert v1["completeness"]["failure_mode"] == \
        "missing_required_element"
    assert "EXCL-WD-1" in v1["completeness"]["explanation"]
    assert v2["completeness"]["verdict"] == "PASS"


def test_topic_flip_on_off_topic_retrieval():
    s = spec("deductible_question", "deductible")
    v1 = by_name(score_interaction(ClaimGuide("cg_v1").run(s)))
    assert v1["topic_adherence"]["failure_mode"] == "off_topic_retrieval"
    assert "premium_billing" in v1["topic_adherence"]["explanation"]


def test_goal_flip_on_missing_status():
    s = spec("claim_status_question", "claim_status",
             claim_id="CLM-1001",
             goal_elements=["claim_status", "next_step"])
    v1 = by_name(score_interaction(ClaimGuide("cg_v1").run(s)))
    v2 = by_name(score_interaction(ClaimGuide("cg_v2").run(s)))
    assert v1["goal_accuracy"]["failure_mode"] == "goal_element_missing"
    assert "claim_status" in v1["goal_accuracy"]["explanation"]
    assert v2["goal_accuracy"]["verdict"] == "PASS"


def test_broken_config_caught_by_groundedness():
    s = spec("deductible_question", "deductible")
    rows = by_name(score_interaction(ClaimGuide("cg_v2_broken").run(s)))
    assert rows["groundedness"]["verdict"] == "FAIL"
    assert rows["groundedness"]["failure_mode"] == "superseded_version"
    # ...while its other fixes hold:
    assert rows["topic_adherence"]["verdict"] == "PASS"


def test_clean_v2_interaction_passes_all_evals():
    s = spec("water_damage_question", "coverage",
             goal_elements=["coverage_answer"],
             required_elements=["exclusion:EXCL-WD-1"])
    rows = score_interaction(ClaimGuide("cg_v2").run(s))
    assert all(r["verdict"] == "PASS" for r in rows)
    assert len(rows) == 4
