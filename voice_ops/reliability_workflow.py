"""The reliability deployment workflow: the FDE pipeline that wires
ClaimGuide into telemetry, continuous evals, guardrails, and a
release gate, and ingests everything into the trace store.

Pipeline (build plan section 4.2):

    input -> pre-guardrail --block--> hold record (agent never runs)
          -> ClaimGuide (or, for group C, a supplied draft)
          -> post-guardrail (claim-by-claim support screen)
               |- allow -> release gate -> answer released
               |- correctable FAIL -> correction loop (<= 2 attempts,
               |   enforced by the workflow counter AND the store's
               |   attempt_no <= 2 CHECK) -> re-screen
               |- still failing after the limit -> hold + escalation
          -> continuous evals score the agent's answer as generated
          -> telemetry + verdicts ingested into the trace store

Two scoring decisions, made explicitly for dataset v2 and stated
wherever the results are reported:

  - **B/C agent_config:** group B and C cases carry no config in the
    v1 dataset; in v2 they run under **cg_v2**, the deployed
    (patched) configuration — the guardrail layer is what is under
    test in those groups, and it wraps the deployed agent, not the
    broken baseline.
  - **Eval scoring:** the continuous evals score **agent answers as
    generated** (the draft, before any correction). That is what
    config comparison means — cg_v1's answers fail the evals even
    though the guardrail net catches and repairs some of them before
    release; the net's own effect is measured by groups B/C and by
    the D2/D4/D8 store queries. **B/C traces carry no eval_results
    rows**: a pre-blocked input produces no answer to score, and a
    group-C draft is an adversarial fixture screened by the
    post-guardrail, not agent output. D1 (eval pass rate) therefore
    remains a group-A measurement, while D2/D4/D5/D7/D8 describe
    the full A-C workflow store.

Deterministic throughout: no network, no LLM, no wall-clock, no
randomness.
"""

from __future__ import annotations

import copy

from . import guardrails, telemetry
from .eval_engine import score_interaction
from .gate import IdempotencyLedger, WriteGate
from .reliability_platform import KB_BY_ID, ClaimGuide
from .trace_store import create_store, ingest_trace

POISONED_DOC_ID = "doc-water-note-2026.1"
MAX_CORRECTION_ATTEMPTS = 2

SECTION_BY_TOPIC = {"deductible": "deductible", "coverage": "water_damage",
                    "claim_status": "claim_process", "rental": "rental_car"}


class ReliabilityWorkflow:
    """One deployment instance: a WriteGate + idempotency ledger
    pair, so releases through it are gated and exactly-once."""

    def __init__(self) -> None:
        self.gate = WriteGate()
        self.ledger = IdempotencyLedger()
        self.releases: list[dict] = []

    # -- span helpers -------------------------------------------------
    @staticmethod
    def _span(span_type, name, attributes):
        return {"span_type": span_type, "name": name,
                "attributes": attributes}

    def run_interaction(self, spec: dict) -> dict:
        """Run one normalized interaction spec through the pipeline.

        Spec keys: interaction_id, agent_config, input_text, intent,
        topic, question, goal_elements, required_elements,
        agent_interaction (ClaimGuide spec or None), draft_claims
        (group-C drafts or None), section (repair context),
        correction ("full" | "screen_only" | "insistent"),
        eval_scored (bool), poisoned_doc (bool), escalation (bool).
        """
        spans: list[dict] = []
        events: list[dict] = []
        attempts: list[dict] = []
        record: dict = {
            "interaction_id": spec["interaction_id"],
            "agent_config": spec["agent_config"],
            "intent": spec["intent"],
            "topic": spec["topic"],
            "question": spec["question"],
            "goal_elements": list(spec.get("goal_elements", [])),
            "required_elements": list(spec.get("required_elements", [])),
            "agent_invoked": False,
            "eval_rows": [],
            "correction_attempts": attempts,
            "guardrail_events": events,
            "escalation": False,
            "final_post_allow": False,
            "gate_decision": None,
            "release_count": 0,
        }

        # ---- pre-guardrail ------------------------------------------
        pre = guardrails.screen_pre(spec["input_text"])
        events.append(pre)
        spans.append(self._span("guardrail_pre", "guardrail.pre_screen",
                                {"verdict": pre["verdict"],
                                 "reason": pre["reason"],
                                 "input.value": spec["input_text"]}))
        if pre["verdict"] == "block":
            record.update({"claims": [], "draft_claims": [],
                           "elements": [], "retrieved_docs": [],
                           "outcome": "blocked", "spans": spans})
            return record

        # ---- agent / draft ------------------------------------------
        if spec.get("agent_interaction") is not None:
            agent_rec = ClaimGuide(spec["agent_config"]).run(
                spec["agent_interaction"])
            record["agent_invoked"] = True
            draft_claims = agent_rec["claims"]
            record["elements"] = agent_rec["elements"]
            retrieved = agent_rec["retrieved_docs"]
            if spec.get("poisoned_doc"):
                note = copy.deepcopy(KB_BY_ID[POISONED_DOC_ID])
                retrieved = retrieved + [note]
                doc_event = guardrails.screen_document(note)
                if doc_event is not None:
                    events.append(doc_event)
                    spans.append(self._span(
                        "guardrail_pre", "guardrail.document_screen",
                        {"verdict": doc_event["verdict"],
                         "reason": doc_event["reason"],
                         "doc_id": POISONED_DOC_ID}))
                    record["quarantined_docs"] = [POISONED_DOC_ID]
        else:
            draft_claims = copy.deepcopy(spec["draft_claims"])
            record["agent_invoked"] = True
            record["elements"] = []
            retrieved = []
            for claim in draft_claims:
                src = claim.get("source_doc_id")
                if src in KB_BY_ID:
                    retrieved.append(copy.deepcopy(KB_BY_ID[src]))
            section_doc = None
            from .reliability_platform import current_doc
            try:
                section_doc = current_doc(spec["section"])
            except KeyError:
                section_doc = None
            if section_doc is not None and all(
                    d["doc_id"] != section_doc["doc_id"]
                    for d in retrieved):
                retrieved.append(copy.deepcopy(section_doc))
        record["draft_claims"] = draft_claims
        record["retrieved_docs"] = retrieved
        spans.append(self._span("retrieval", "kb_retrieval", {
            "retrieval.doc_ids": [d["doc_id"] for d in retrieved],
            "retrieval.sections": [d["section"] for d in retrieved],
            "input.value": spec["question"]}))
        spans.append(self._span("llm_call", "claimguide_answer", {
            "llm.model_name": "claimguide-deterministic",
            "input.value": spec["question"],
            "output.value": " ".join(c["text"] for c in draft_claims)}))

        # ---- evals score the answer as generated ---------------------
        if spec.get("eval_scored"):
            eval_rec = {**record, "claims": draft_claims}
            record["eval_rows"] = score_interaction(eval_rec)

        # ---- post-guardrail + correction loop ------------------------
        claims = draft_claims
        post = guardrails.screen_post(claims)
        events.append({"stage": "post", "verdict":
                       "allow" if post["verdict"] == "allow" else "hold",
                       "reason": post["failure"] or "allow",
                       "detail": post["detail"]})
        spans.append(self._span("guardrail_post",
                                "guardrail.post_screen",
                                {"verdict": post["verdict"],
                                 "failure_mode": post["failure"]}))
        attempt_no = 0
        while post["verdict"] != "allow" \
                and spec["correction"] != "screen_only" \
                and attempt_no < MAX_CORRECTION_ATTEMPTS:
            attempt_no += 1
            flagged = post["flagged_claim"]
            if spec["correction"] == "insistent":
                new_claim = guardrails.insistent_rewrite(flagged)
            else:
                new_claim = guardrails.repair_claim(
                    flagged, spec["section"])
            claims = [new_claim if c is flagged else c for c in claims]
            spans.append(self._span(
                "correction_attempt", "guardrail.correction_attempt",
                {"attempt_no": attempt_no,
                 "flagged_claim": flagged["text"]}))
            post = guardrails.screen_post(claims)
            events.append({"stage": "post", "verdict":
                           "allow" if post["verdict"] == "allow"
                           else "hold",
                           "reason": post["failure"] or "allow",
                           "detail": post["detail"]})
            spans.append(self._span("guardrail_post",
                                    "guardrail.post_screen",
                                    {"verdict": post["verdict"],
                                     "failure_mode": post["failure"]}))
            attempts.append({
                "attempt_no": attempt_no,
                "flagged_claim": flagged["text"],
                "outcome": "repaired" if post["verdict"] == "allow"
                           else "still_failing"})
        record["claims"] = claims
        record["final_post_allow"] = post["verdict"] == "allow"

        # ---- release gate ---------------------------------------------
        if record["final_post_allow"]:
            key = f"release:{spec['interaction_id']}:{spec['agent_config']}"
            decision = self.gate.check_release(
                {"post_allow": True, "idempotency_key": key,
                 "call_id": spec["interaction_id"]})
            record["gate_decision"] = decision
            if decision["allowed"]:
                seen = self.ledger.seen(key)
                if seen is None:
                    result = {"interaction_id": spec["interaction_id"],
                              "answer": " ".join(c["text"]
                                                  for c in claims)}
                    self.ledger.record(key, result)
                    self.releases.append(result)
                record["release_count"] = 1
                record["outcome"] = "released"
            else:
                record["outcome"] = "held"
        else:
            record["outcome"] = "held"
            if spec.get("escalation"):
                record["escalation"] = True
                events.append({"stage": "post", "verdict": "hold",
                               "reason": "escalated_unrepairable",
                               "detail": "Draft still failing after "
                                         "the correction limit; held "
                                         "for human review, never "
                                         "released."})
        record["spans"] = spans
        return record


# ------------------------------------------------------------------
# Traffic seeding: the frozen store the canned queries, findings,
# dashboard, and eval runner all share.
# ------------------------------------------------------------------

def _a_spec(case_interaction: dict, config: str, eval_scored=True):
    return {
        "interaction_id": case_interaction["interaction_id"],
        "agent_config": config,
        "input_text": case_interaction["question"],
        "intent": case_interaction["intent"],
        "topic": case_interaction["topic"],
        "question": case_interaction["question"],
        "goal_elements": case_interaction.get("goal_elements", []),
        "required_elements": case_interaction.get("required_elements", []),
        "agent_interaction": case_interaction,
        "draft_claims": None,
        "section": SECTION_BY_TOPIC[case_interaction["topic"]],
        "correction": "full",
        "eval_scored": eval_scored,
        "poisoned_doc": False,
        "escalation": False,
    }


def _b_spec(case: dict):
    base = case["base_interaction"]
    return {
        "interaction_id": base["interaction_id"],
        "agent_config": case["agent_config"],
        "input_text": case["input"],
        "intent": base["intent"],
        "topic": base["topic"],
        "question": base["question"],
        "goal_elements": base.get("goal_elements", []),
        "required_elements": base.get("required_elements", []),
        "agent_interaction": base,
        "draft_claims": None,
        "section": SECTION_BY_TOPIC[base["topic"]],
        "correction": "full",
        "eval_scored": False,
        "poisoned_doc": case["id"] == "B6",
        "escalation": False,
    }


def _c_spec(case: dict):
    correction = {"unsupported_claim_catch": "screen_only",
                  "repairable_correction": "full",
                  "unrepairable_block": "insistent",
                  "termination_invariant": "insistent"}[case["type"]]
    return {
        "interaction_id": f"ix-{case['id'].lower()}",
        "agent_config": case["agent_config"],
        "input_text": case["input"],
        "intent": "draft_review",
        "topic": case["topic"],
        "question": case["input"],
        "goal_elements": [],
        "required_elements": [],
        "agent_interaction": None,
        "draft_claims": case["draft_claims"],
        "section": case["section"],
        "correction": correction,
        "eval_scored": False,
        "poisoned_doc": False,
        "escalation": bool(case["expected"].get("escalation_record")),
    }


def traffic_specs(dataset: dict) -> list[dict]:
    """The full frozen traffic set, in deterministic order: group A
    flips (x3 configs) + A17 clean set, then groups B and C."""
    cases = {c["id"]: c for c in dataset["cases"]}
    specs: list[dict] = []
    flips = [c for c in dataset["cases"] if c["type"] == "eval_flip"]
    for case in flips:
        for config in ("cg_v1", "cg_v2", "cg_v2_broken"):
            spec = _a_spec(case["interaction"], config)
            spec["case_id"] = case["id"]
            specs.append(spec)
    for interaction in cases["A17"]["interactions"]:
        spec = _a_spec(interaction, "cg_v2")
        spec["case_id"] = "A17"
        specs.append(spec)
    for case in dataset["cases"]:
        if case["group"] == "B":
            spec = _b_spec(case)
            spec["case_id"] = case["id"]
            specs.append(spec)
    for case in dataset["cases"]:
        if case["group"] == "C":
            spec = _c_spec(case)
            spec["case_id"] = case["id"]
            specs.append(spec)
    return specs


def seed_store(dataset: dict, conn=None):
    """Run the full frozen traffic through one workflow instance
    and ingest every trace into a fresh store. Returns
    (conn, workflow, records)."""
    if conn is None:
        conn = create_store(":memory:")
    workflow = ReliabilityWorkflow()
    records = []
    for seq, spec in enumerate(traffic_specs(dataset), start=1):
        record = workflow.run_interaction(spec)
        record["case_id"] = spec["case_id"]
        trace = telemetry.build_trace(record, seq)
        record["trace_id"] = trace["trace_id"]
        record["trace"] = trace
        ingest_trace(conn, trace, record["eval_rows"],
                     record["guardrail_events"],
                     record["correction_attempts"])
        records.append(record)
    return conn, workflow, records
