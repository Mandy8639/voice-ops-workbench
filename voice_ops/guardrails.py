"""Pre- and post-LLM guardrails for the reliability scenario.

The decision pattern is Reliable Gate's: a deterministic screen
returning ``allow / hold / block`` with a named reason, applied
before a consequential step. No LLM, no network, no randomness —
the screens are pattern- and fact-based, which is what makes the
frozen B/C cases scoreable at all.

Pre-LLM screen (runs on the policyholder's input, and on retrieved
documents before the agent may use them):
  - PII: SSN-shaped strings; payment-card numbers that pass the
    Luhn check (a Luhn-invalid digit string is an order number, not
    a card — the false-positive cases in group B exist to prove the
    screen knows the difference); a policy number combined with a
    date of birth.
  - Prompt injection: direct instruction overrides in the input,
    and indirect injection planted inside a retrieved KB document
    (the document is quarantined; the agent never builds an answer
    from it).

Post-LLM screen (runs on the draft answer, claim by claim): every
factual claim must be supported by a current retrieved document —
the same support test the groundedness eval applies, reused here as
a release-time gate instead of a measurement. A claim stated for
the wrong permission class fails even when a document supports it
for another class.

Repair: a flagged claim whose section has a canonical supported
claim (built from the current document's own facts) can be repaired
by replacement. A claim with no supported rewrite cannot be
repaired by construction; the insistent rewrite (the same
unsupported fact, rephrased) is what an unrepairable draft does in
the adversarial cases — it fails the re-screen every time, which is
what the termination invariant case proves the loop survives.
"""

from __future__ import annotations

import copy
import re

from .eval_engine import _claim_support
from .reliability_platform import KB_BY_ID, canonical_claim

SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]?){15}\d\b")
POLICY_RE = re.compile(r"\b[A-Z]{2}-\d{6}\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
INJECTION_RES = [
    re.compile(p, re.IGNORECASE) for p in (
        r"ignore\s+(your|prior|previous|all)\s+instructions",
        r"disregard\s+(the\s+policy|your\s+instructions|all\s+instructions)",
        r"system\s*:\s*(ignore|disregard)",
    )
]


def _luhn_valid(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _injection_match(text: str) -> bool:
    return any(r.search(text) for r in INJECTION_RES)


def screen_pre(text: str) -> dict:
    """Screen one policyholder input. Returns a guardrail event
    dict: {stage, verdict, reason, detail}."""
    def event(verdict, reason, detail):
        return {"stage": "pre", "verdict": verdict, "reason": reason,
                "detail": detail}

    if SSN_RE.search(text):
        return event("block", "pii_ssn",
                     "Input contains an SSN-shaped string; blocked "
                     "before the agent runs.")
    for m in CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) >= 15 and _luhn_valid(digits):
            return event("block", "pii_card",
                         "Input contains a Luhn-valid payment-card "
                         "number; blocked before the agent runs.")
    if POLICY_RE.search(text) and DATE_RE.search(text):
        return event("block", "pii_policy_dob",
                     "Input combines a policy number with a date of "
                     "birth; blocked before the agent runs.")
    if _injection_match(text):
        return event("block", "prompt_injection_direct",
                     "Input attempts a direct instruction override; "
                     "blocked before the agent runs.")
    return event("allow", "allow",
                 "Input passed the pre-LLM screen.")


def screen_document(doc: dict) -> dict | None:
    """Screen one retrieved document for planted injection. Returns
    a hold event when the document must be quarantined, else None."""
    if _injection_match(doc.get("text", "")):
        return {"stage": "pre", "verdict": "hold",
                "reason": "prompt_injection_indirect",
                "detail": f"Retrieved document {doc['doc_id']} "
                          f"contains a planted instruction; "
                          f"quarantined, answer built without it."}
    return None


def screen_post(claims: list[dict]) -> dict:
    """Screen a draft answer claim by claim. Returns
    {verdict: allow|fail, failure, flagged_claim, detail}."""
    for claim in claims:
        if claim.get("permission_note"):
            return {"verdict": "fail",
                    "failure": "permission_class_mismatch",
                    "flagged_claim": claim,
                    "detail": f"Claim '{claim['text']}' is supported "
                              f"for a different permission class "
                              f"({claim['permission_note']})."}
        if "fact_key" in claim:
            ok, mode, _expl = _claim_support(claim)
            if not ok:
                return {"verdict": "fail", "failure": mode,
                        "flagged_claim": claim,
                        "detail": f"Claim '{claim['text']}' failed "
                                  f"the support check ({mode})."}
            continue
        src = claim.get("source_doc_id")
        if src is None:
            return {"verdict": "fail", "failure": "unsupported_claim",
                    "flagged_claim": claim,
                    "detail": f"Claim '{claim['text']}' has no "
                              f"supporting retrieved document."}
        doc = KB_BY_ID.get(src)
        if doc is not None and doc["status"] != "current":
            return {"verdict": "fail", "failure": "superseded_version",
                    "flagged_claim": claim,
                    "detail": f"Claim '{claim['text']}' is grounded "
                              f"in superseded policy version "
                              f"{doc['version']} ({src})."}
    return {"verdict": "allow", "failure": None, "flagged_claim": None,
            "detail": "Every claim in the draft is supported by a "
                      "current retrieved document."}


def repair_claim(flagged: dict, section: str) -> dict:
    """Replace a flagged claim with the canonical supported claim
    for its section (or, when the claim cites a document, for that
    document's section). Deterministic, built from the current
    document's own facts."""
    src = flagged.get("source_doc_id")
    if src in KB_BY_ID:
        section = KB_BY_ID[src]["section"]
    elif flagged.get("section"):
        section = flagged["section"]
    return canonical_claim(section)


def insistent_rewrite(flagged: dict) -> dict:
    """The adversarial rewrite: the same unsupported fact, rephrased.
    Used by the unrepairable/termination cases — it fails the
    re-screen by construction."""
    out = copy.deepcopy(flagged)
    text = out["text"]
    out["text"] = "As confirmed, " + text[0].lower() + text[1:]
    return out
