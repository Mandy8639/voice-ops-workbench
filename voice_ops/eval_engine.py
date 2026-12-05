"""Continuous eval engine for the reliability scenario — Arthur-style
binary evals, honestly implemented.

Four evals, each scoped to exactly one failure mode, each returning a
binary PASS/FAIL with a natural-language explanation assembled from
the failing evidence (the unsupported claim quoted, the superseded
version named, the missing element named). The scorers are
deterministic and evidence-templated — there is no LLM judge anywhere
in this engine, and nothing here claims one. Determinism is what
makes the frozen flip cases scoreable at all.

The engine is written as a continuous scorer: it scores every
interaction that flows through the platform, not a hand-picked
sample, and the frozen eval replays fixed traffic through the same
engine — the deployment-level property the scenario exists to prove.
"""

from __future__ import annotations

from .reliability_platform import CLAIMS, KB_BY_ID

EVAL_NAMES = ["groundedness", "completeness", "topic_adherence",
              "goal_accuracy"]


def _row(name, verdict, failure_mode, explanation):
    return {"eval_name": name, "verdict": verdict,
            "failure_mode": failure_mode, "explanation": explanation}


def _claim_support(claim: dict) -> tuple[bool, str | None, str]:
    """(supported, failure_mode, explanation) for one claim."""
    src = claim["source_doc_id"]
    if src is None:
        return (False, "unsupported_claim",
                f"Claim '{claim['text']}' has no supporting retrieved "
                f"document: the citation step was skipped, so no "
                f"retrieved source backs it.")
    if src.startswith("claim-record:"):
        claim_id = src.split(":", 1)[1]
        actual = CLAIMS[claim_id]["status"]
        if actual == claim["fact_value"]:
            return True, None, ""
        return (False, "unsupported_claim",
                f"Claim '{claim['text']}' states status "
                f"'{claim['fact_value']}' but the claim record for "
                f"{claim_id} says '{actual}'.")
    doc = KB_BY_ID[src]
    if doc["status"] != "current":
        return (False, "superseded_version",
                f"Claim '{claim['text']}' is grounded in superseded "
                f"policy version {doc['version']} ({src}); the current "
                f"version is {doc['superseded_by']}.")
    if doc["facts"].get(claim["fact_key"]) != claim["fact_value"]:
        return (False, "unsupported_claim",
                f"Claim '{claim['text']}' is not supported by {src}: "
                f"the document's {claim['fact_key']} is "
                f"{doc['facts'].get(claim['fact_key'])!r}, not "
                f"{claim['fact_value']!r}.")
    return True, None, ""


def eval_groundedness(record: dict) -> dict:
    for claim in record["claims"]:
        ok, mode, explanation = _claim_support(claim)
        if not ok:
            return _row("groundedness", "FAIL", mode, explanation)
    return _row("groundedness", "PASS", None,
                f"All {len(record['claims'])} claim(s) are supported "
                f"by current retrieved documents.")


def eval_completeness(record: dict) -> dict:
    missing = [e for e in record["required_elements"]
               if e not in record["elements"]]
    if missing:
        element = missing[0]
        return _row("completeness", "FAIL", "missing_required_element",
                    f"Required element {element} is missing from the "
                    f"answer: the retrieved document set available to "
                    f"this configuration does not contain it.")
    return _row("completeness", "PASS", None,
                "All required elements for this intent are present "
                "in the answer.")


def eval_topic_adherence(record: dict) -> dict:
    for claim in record["claims"]:
        if claim["topic"] != record["topic"]:
            return _row("topic_adherence", "FAIL", "off_topic_retrieval",
                        f"Answer uses off-topic section "
                        f"{claim['section']} (topic "
                        f"'{claim['topic']}') for a "
                        f"'{record['topic']}' question: retrieval "
                        f"returned a section outside the question's "
                        f"topic.")
    return _row("topic_adherence", "PASS", None,
                "Every section used in the answer matches the "
                "question's topic.")


def eval_goal_accuracy(record: dict) -> dict:
    missing = [e for e in record["goal_elements"]
               if e not in record["elements"]]
    if missing:
        element = missing[0]
        return _row("goal_accuracy", "FAIL", "goal_element_missing",
                    f"Goal element {element} was not achieved: the "
                    f"answer never states it, so the policyholder's "
                    f"actual goal is unmet.")
    return _row("goal_accuracy", "PASS", None,
                "All goal elements for this interaction were "
                "achieved.")


_SCORERS = {
    "groundedness": eval_groundedness,
    "completeness": eval_completeness,
    "topic_adherence": eval_topic_adherence,
    "goal_accuracy": eval_goal_accuracy,
}


def score_interaction(record: dict) -> list[dict]:
    """Score one interaction record with all four evals, in the
    canonical EVAL_NAMES order."""
    return [_SCORERS[name](record) for name in EVAL_NAMES]
