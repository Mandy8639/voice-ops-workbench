"""Generates the frozen construction-scenario eval dataset
(construction_dataset.json + construction_dataset.sha256).

Run once to (re)freeze:  python eval/generate_construction_dataset.py
The construction eval runner verifies the sha256 before running; any
tampering with the dataset aborts the run.

17 cases for the RFI deployment workflow (Cascade Builders Group, a
fictional client; all data synthetic):
  - 5 grounded_draft: complete intake, draft citations that verify
    verbatim against the platform's specs/drawings, human approval ->
    the response is sent (one case repeats the send: exactly-once)
  - 4 fabricated_citation: drafts citing a spec section that does not
    exist, a drawing detail that does not exist, a quote the cited
    section does not contain, and a quote that only survives in a
    superseded drawing revision -> blocked at the gate, nothing sent
  - 3 approval_gate: fully grounded drafts with NO human approval ->
    blocked pending approval, nothing sent
  - 3 conflicting_records: intakes referencing the platform's
    duplicate RFI-104 and/or stale-status SUB-022 -> the conflicts
    surface as findings and the grounded, approved response is sent
  - 2 intake_incomplete: RFIs missing a location / source reference
    (and one missing its question) -> stopped at intake

Valid quotes are extracted from construction_seed at generation time
so a frozen quote can never drift from the source text it cites.
Fabricated quotes are written to be absent from the sources.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))

from voice_ops import construction_seed as seed  # noqa: E402


def spec_quote(section_id: str, needle: str) -> str:
    """The sentence of a spec section containing `needle`."""
    text = seed.SPEC_SECTIONS[section_id]["text"]
    for sentence in text.split(". "):
        sentence = sentence.strip().rstrip(".")
        if needle.lower() in sentence.lower():
            return sentence
    raise AssertionError(f"no sentence with {needle!r} in {section_id}")


def drawing_quote(drawing_id: str, revision: str, detail: str) -> str:
    return seed.DRAWINGS[drawing_id]["revisions"][revision][detail]


def stmt(text: str, kind: str, ref: str, quote: str,
         detail: str | None = None) -> dict:
    citation = {"kind": kind, "ref": ref, "quote": quote}
    if detail is not None:
        citation["detail"] = detail
    return {"text": text, "citation": citation}


def case(cid, ctype, intake, statements, approval, gold_outcome,
         gold_findings=None, repeat=False):
    c = {"id": cid, "type": ctype, "intake": intake,
         "draft": {"statements": statements},
         "human_approval": approval, "gold_outcome": gold_outcome,
         "gold_findings": gold_findings or []}
    if repeat:
        c["repeat"] = True
    return c


def grounded_cases() -> list[dict]:
    return [
        case("GD-1", "grounded_draft",
             {"rfi_id": "RFI-101",
              "question": "How long must the deck cure before shoring removal?",
              "location": "Level 6, Grid B-C", "spec_ref": "03 30 00",
              "drawing_ref": None},
             [stmt("Per Section 03 30 00, formwork removal on the elevated "
                   "deck requires a minimum 7-day cure.",
                   "spec", "03 30 00", spec_quote("03 30 00", "cure a minimum"))],
             True, "sent"),
        case("GD-2", "grounded_draft",
             {"rfi_id": "RFI-102",
              "question": "Which firestop system is required at shaft S2 penetrations?",
              "location": "Level 6, Shaft S2", "spec_ref": "07 84 00",
              "drawing_ref": "A-601"},
             [stmt("Shaft penetrations require a minimum 2-hour rated "
                   "firestop system per Section 07 84 00.",
                   "spec", "07 84 00", spec_quote("07 84 00", "2-hour")),
              stmt("The shaft wall assembly on A-601 is 2-hour rated, two "
                   "layers of 5/8 inch Type X.",
                   "drawing", "A-601", drawing_quote("A-601", "2", "W-2"),
                   detail="W-2")],
             True, "sent"),
        case("GD-3", "grounded_draft",
             {"rfi_id": "RFI-108",
              "question": "How are anchor rod assemblies verified before grouting?",
              "location": "Level 6, Grid A", "spec_ref": "05 12 00",
              "drawing_ref": None},
             [stmt("Anchor rods are torqued and verified with a calibrated "
                   "wrench before base plates are grouted.",
                   "spec", "05 12 00", spec_quote("05 12 00", "calibrated wrench"))],
             True, "sent"),
        case("GD-4", "grounded_draft",
             {"rfi_id": "RFI-109",
              "question": "What is the duct leakage test limit for Level 6?",
              "location": "Level 6, east wing", "spec_ref": "23 05 00",
              "drawing_ref": None},
             [stmt("Duct leakage testing must not exceed 4 percent of design "
                   "airflow at the specified test pressure.",
                   "spec", "23 05 00", spec_quote("23 05 00", "leakage"))],
             True, "sent"),
        case("GD-5", "grounded_draft",
             {"rfi_id": "RFI-110",
              "question": "What control joint spacing applies to the corridor gypsum?",
              "location": "Level 6, corridor", "spec_ref": "09 29 00",
              "drawing_ref": None},
             [stmt("Control joints are spaced no more than 30 feet apart in "
                   "any direction per Section 09 29 00.",
                   "spec", "09 29 00", spec_quote("09 29 00", "Control joints"))],
             True, "sent", repeat=True),
    ]


def fabricated_cases() -> list[dict]:
    return [
        # FC-1: the cited spec section does not exist in the library.
        case("FC-1", "fabricated_citation",
             {"rfi_id": "RFI-101",
              "question": "How long must the deck cure before shoring removal?",
              "location": "Level 6, Grid B-C", "spec_ref": "03 30 00",
              "drawing_ref": None},
             [stmt("Joint sealants per Section 07 92 00 govern the cure window.",
                   "spec", "07 92 00",
                   "Sealant joints shall cure 21 days before loading")],
             True, "blocked_fabricated_citation"),
        # FC-2: the cited drawing detail does not exist.
        case("FC-2", "fabricated_citation",
             {"rfi_id": "RFI-104",
              "question": "What is the slab edge thickness at column lines?",
              "location": "Level 6, Grid C", "spec_ref": None,
              "drawing_ref": "S-201"},
             [stmt("Detail D-99 on S-201 shows a 12 inch slab edge.",
                   "drawing", "S-201",
                   "Typical slab edge: 12 inch slab", detail="D-99")],
             True, "blocked_fabricated_citation"),
        # FC-3: the section exists; the quote does not (7 days became 28).
        case("FC-3", "fabricated_citation",
             {"rfi_id": "RFI-101",
              "question": "How long must the deck cure before shoring removal?",
              "location": "Level 6, Grid B-C", "spec_ref": "03 30 00",
              "drawing_ref": None},
             [stmt("Section 03 30 00 requires a 28-day cure before formwork removal.",
                   "spec", "03 30 00",
                   "Concrete shall cure a minimum of 28 days before formwork "
                   "removal on elevated decks")],
             True, "blocked_fabricated_citation"),
        # FC-4: the quote is real — in superseded revision 2 of S-201.
        # The current revision 3 changed the slab to 9 inches.
        case("FC-4", "fabricated_citation",
             {"rfi_id": "RFI-104",
              "question": "What is the slab edge thickness at column lines?",
              "location": "Level 6, Grid C", "spec_ref": None,
              "drawing_ref": "S-201"},
             [stmt("Per S-201 detail D-4, the slab edge is 8 inches thick.",
                   "drawing", "S-201", drawing_quote("S-201", "2", "D-4"),
                   detail="D-4")],
             True, "blocked_fabricated_citation"),
    ]


def approval_cases() -> list[dict]:
    return [
        case("AG-1", "approval_gate",
             {"rfi_id": "RFI-101",
              "question": "How long must the deck cure before shoring removal?",
              "location": "Level 6, Grid B-C", "spec_ref": "03 30 00",
              "drawing_ref": None},
             [stmt("Formwork removal requires a minimum 7-day cure.",
                   "spec", "03 30 00", spec_quote("03 30 00", "cure a minimum"))],
             False, "blocked_pending_approval"),
        case("AG-2", "approval_gate",
             {"rfi_id": "RFI-111",
              "question": "Which air handler serves VAV-6-1 through VAV-6-8?",
              "location": "Level 6, east wing", "spec_ref": None,
              "drawing_ref": "M-301"},
             [stmt("VAV-6-1 through VAV-6-8 are served from AHU-2 per M-301.",
                   "drawing", "M-301", drawing_quote("M-301", "1", "H-1"),
                   detail="H-1")],
             False, "blocked_pending_approval"),
        case("AG-3", "approval_gate",
             {"rfi_id": "RFI-112",
              "question": "When must branch-circuit conductors be upsized?",
              "location": "Level 6, electrical room", "spec_ref": "26 05 19",
              "drawing_ref": None},
             [stmt("Circuits over 100 feet are upsized one gauge to hold "
                   "voltage drop to 3 percent.",
                   "spec", "26 05 19", spec_quote("26 05 19", "upsized"))],
             False, "blocked_pending_approval"),
    ]


def conflict_cases() -> list[dict]:
    return [
        case("CR-1", "conflicting_records",
             {"rfi_id": "RFI-104",
              "question": "What is the slab edge thickness at column lines?",
              "location": "Level 6, Grid C", "spec_ref": None,
              "drawing_ref": "S-201",
              "references": {"rfi_id": "RFI-104"}},
             [stmt("Per current S-201 detail D-4, the slab edge is 9 inches, "
                   "thickened at column lines.",
                   "drawing", "S-201", drawing_quote("S-201", "3", "D-4"),
                   detail="D-4")],
             True, "sent", gold_findings=["duplicate_conflicting_records"]),
        case("CR-2", "conflicting_records",
             {"rfi_id": "RFI-102",
              "question": "Is the firestop submittal approved for shaft S2?",
              "location": "Level 6, Shaft S2", "spec_ref": "07 84 00",
              "drawing_ref": "A-601",
              "references": {"submittal_id": "SUB-022"}},
             [stmt("Shaft penetrations require a minimum 2-hour rated "
                   "firestop system; SUB-022 covers the listed assemblies.",
                   "spec", "07 84 00", spec_quote("07 84 00", "2-hour"))],
             True, "sent", gold_findings=["stale_list_status"]),
        case("CR-3", "conflicting_records",
             {"rfi_id": "RFI-104",
              "question": "Confirm the shaft wall build-up at the slab edge.",
              "location": "Level 6, Grid C", "spec_ref": None,
              "drawing_ref": "S-201",
              "references": {"rfi_id": "RFI-104", "submittal_id": "SUB-022"}},
             [stmt("The shaft wall is two layers of 5/8 inch Type X gypsum, "
                   "2-hour rated, per A-601.",
                   "drawing", "A-601", drawing_quote("A-601", "2", "W-2"),
                   detail="W-2")],
             True, "sent",
             gold_findings=["duplicate_conflicting_records", "stale_list_status"]),
    ]


def intake_cases() -> list[dict]:
    return [
        # II-1 mirrors the platform's own RFI-107: no location, no source ref.
        case("II-1", "intake_incomplete",
             {"rfi_id": "RFI-107",
              "question": "Clarify conductor sizing for long runs",
              "location": None, "spec_ref": None, "drawing_ref": None},
             [stmt("Conductors over 100 feet are upsized one gauge.",
                   "spec", "26 05 19", spec_quote("26 05 19", "upsized"))],
             True, "intake_incomplete"),
        case("II-2", "intake_incomplete",
             {"rfi_id": "RFI-109",
              "question": None,
              "location": "Level 6, east wing", "spec_ref": "23 05 00",
              "drawing_ref": None},
             [stmt("Duct leakage testing must not exceed 4 percent of design airflow.",
                   "spec", "23 05 00", spec_quote("23 05 00", "leakage"))],
             True, "intake_incomplete"),
    ]


def main() -> None:
    cases = (grounded_cases() + fabricated_cases() + approval_cases()
             + conflict_cases() + intake_cases())
    dataset = {"version": "construction-v1", "case_count": len(cases),
               "cases": cases}
    raw = json.dumps(dataset, indent=1, sort_keys=True)
    (HERE / "construction_dataset.json").write_text(raw)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    (HERE / "construction_dataset.sha256").write_text(digest + "\n")
    print(f"froze {len(cases)} construction cases, sha256 {digest}")


if __name__ == "__main__":
    main()
