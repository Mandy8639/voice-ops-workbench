"""Deterministic seed data for the mock construction project platform.

The fictional client: Cascade Builders Group, building the Harborview
Medical Tower Level 6 fit-out. The platform holds the project record an
FDE would be handed on day one: spec sections, drawings, RFIs,
submittals, and daily logs — all synthetic, written for this scenario.

The imperfections seeded here are the platform's documented defects
(see construction_platform.py): duplicate/conflicting RFI records, a
stale submittal list status, missing required fields, and a drawing
index that lags the current drawing revision.
"""

from __future__ import annotations

PROJECT = {
    "project_id": "PRJ-HMT-L6",
    "name": "Harborview Medical Tower — Level 6 Fit-Out",
    "client": "Cascade Builders Group",
    "owner": "Harborview Health",
}

# -- spec library ------------------------------------------------------
# section_id -> {title, text}. Draft citations are verified against
# these texts: a citation's quote must appear verbatim in the section.
SPEC_SECTIONS = {
    "03 30 00": {
        "title": "Cast-in-Place Concrete",
        "text": (
            "Concrete shall cure a minimum of 7 days before formwork "
            "removal on elevated decks. Minimum compressive strength at "
            "28 days shall be 4,000 psi for structural slabs. Cold-weather "
            "concreting requires heated enclosures when ambient "
            "temperature falls below 40 degrees F."
        ),
    },
    "05 12 00": {
        "title": "Structural Steel",
        "text": (
            "Anchor rod assemblies shall be torqued and verified with a "
            "calibrated wrench before base plates are grouted. High-strength "
            "bolted connections shall be snug-tight unless the drawings "
            "note pretensioned joints."
        ),
    },
    "07 84 00": {
        "title": "Firestopping",
        "text": (
            "Penetrations through fire-rated assemblies shall be sealed "
            "with a listed firestop system rated equal to the assembly. "
            "Shaft wall penetrations require a minimum 2-hour rated system."
        ),
    },
    "09 29 00": {
        "title": "Gypsum Board",
        "text": (
            "Gypsum board on shaft walls shall be two layers of 5/8 inch "
            "Type X with staggered joints. Control joints shall be spaced "
            "no more than 30 feet apart in any direction."
        ),
    },
    "23 05 00": {
        "title": "Common Work Results for HVAC",
        "text": (
            "Duct leakage testing shall not exceed 4 percent of design "
            "airflow at the specified test pressure. Flexible duct runs "
            "shall not exceed 5 feet in length."
        ),
    },
    "26 05 19": {
        "title": "Low-Voltage Electrical Power Conductors and Cables",
        "text": (
            "Conductors for branch circuits over 100 feet shall be upsized "
            "one gauge to limit voltage drop to 3 percent. Conductor "
            "insulation shall be rated 600 volts minimum."
        ),
    },
}

# -- drawings ------------------------------------------------------------
# drawing_id -> {title, current_revision, revisions: {rev: {detail: text}}}
# Citations verify against the CURRENT revision only: a quote from a
# superseded revision does not support a draft today.
DRAWINGS = {
    "S-201": {
        "title": "Level 6 Framing Plan",
        "current_revision": "3",
        "revisions": {
            "2": {
                "D-4": "Typical slab edge: 8 inch slab, #5 bars at 12 inches o.c.",
                "D-7": "Beam pockets at grid C: 18 inches deep, grout solid.",
            },
            "3": {
                "D-4": "Typical slab edge: 9 inch slab, #5 bars at 12 inches o.c., thickened at column lines.",
                "D-7": "Beam pockets at grid C: 18 inches deep, grout solid.",
            },
        },
    },
    "A-601": {
        "title": "Wall Types and Fire Ratings",
        "current_revision": "2",
        "revisions": {
            "2": {
                "W-2": "Shaft wall assembly: two layers 5/8 inch Type X gypsum, 2-hour rated.",
                "W-5": "Corridor partition: single layer 5/8 inch Type X each side, 1-hour rated.",
            },
        },
    },
    "M-301": {
        "title": "Level 6 HVAC Plan",
        "current_revision": "1",
        "revisions": {
            "1": {
                "H-1": "VAV boxes VAV-6-1 through VAV-6-8 are served from AHU-2.",
                "H-3": "Return air plenum above corridor ceiling, Level 6 east wing.",
            },
        },
    },
}

# The platform's drawing INDEX is a cached projection and lags reality
# (imperfection #4): it still lists S-201 at revision 2.
DRAWING_INDEX = [
    {"drawing_id": "S-201", "title": "Level 6 Framing Plan", "revision": "2"},
    {"drawing_id": "A-601", "title": "Wall Types and Fire Ratings", "revision": "2"},
    {"drawing_id": "M-301", "title": "Level 6 HVAC Plan", "revision": "1"},
]

# -- RFIs ------------------------------------------------------------------
# List-view rows (what the platform's RFI list endpoint returns). Note
# RFI-104 twice with conflicting statuses (imperfection #1) and RFI-107
# missing its spec reference and location (imperfection #3).
RFI_LIST_ROWS = [
    {"rfi_id": "RFI-101", "subject": "Slab cure time before shoring removal",
     "status": "open", "location": "Level 6, Grid B-C",
     "spec_ref": "03 30 00", "drawing_ref": None},
    {"rfi_id": "RFI-102", "subject": "Firestop system for shaft penetrations",
     "status": "answered", "location": "Level 6, Shaft S2",
     "spec_ref": "07 84 00", "drawing_ref": "A-601"},
    {"rfi_id": "RFI-104", "subject": "Slab edge thickness at column lines",
     "status": "open", "location": "Level 6, Grid C",
     "spec_ref": None, "drawing_ref": "S-201"},
    {"rfi_id": "RFI-104", "subject": "Slab edge thickness at column lines",
     "status": "answered", "location": "Level 6, Grid C",
     "spec_ref": None, "drawing_ref": "S-201"},
    {"rfi_id": "RFI-107", "subject": "Clarify conductor sizing for long runs",
     "status": "open", "location": None,
     "spec_ref": None, "drawing_ref": None},
    {"rfi_id": "RFI-108", "subject": "Anchor rod torque verification",
     "status": "open", "location": "Level 6, Grid A",
     "spec_ref": "05 12 00", "drawing_ref": None},
    {"rfi_id": "RFI-109", "subject": "Duct leakage test threshold",
     "status": "open", "location": "Level 6, east wing",
     "spec_ref": "23 05 00", "drawing_ref": None},
    {"rfi_id": "RFI-110", "subject": "Gypsum control joint spacing",
     "status": "open", "location": "Level 6, corridor",
     "spec_ref": "09 29 00", "drawing_ref": None},
    {"rfi_id": "RFI-111", "subject": "VAV box air supply source",
     "status": "open", "location": "Level 6, east wing",
     "spec_ref": None, "drawing_ref": "M-301"},
    {"rfi_id": "RFI-112", "subject": "Conductor upsizing for long branch runs",
     "status": "open", "location": "Level 6, electrical room",
     "spec_ref": "26 05 19", "drawing_ref": None},
]

# Detail-view records (authoritative). RFI-104's detail record is the
# answered one; the "open" list row is a stale sync duplicate.
RFI_DETAILS = {
    "RFI-101": {"rfi_id": "RFI-101", "subject": "Slab cure time before shoring removal",
                "status": "open", "location": "Level 6, Grid B-C",
                "spec_ref": "03 30 00", "drawing_ref": None},
    "RFI-102": {"rfi_id": "RFI-102", "subject": "Firestop system for shaft penetrations",
                "status": "answered", "location": "Level 6, Shaft S2",
                "spec_ref": "07 84 00", "drawing_ref": "A-601"},
    "RFI-104": {"rfi_id": "RFI-104", "subject": "Slab edge thickness at column lines",
                "status": "answered", "location": "Level 6, Grid C",
                "spec_ref": None, "drawing_ref": "S-201"},
    "RFI-107": {"rfi_id": "RFI-107", "subject": "Clarify conductor sizing for long runs",
                "status": "open", "location": None,
                "spec_ref": None, "drawing_ref": None},
    "RFI-108": {"rfi_id": "RFI-108", "subject": "Anchor rod torque verification",
                "status": "open", "location": "Level 6, Grid A",
                "spec_ref": "05 12 00", "drawing_ref": None},
    "RFI-109": {"rfi_id": "RFI-109", "subject": "Duct leakage test threshold",
                "status": "open", "location": "Level 6, east wing",
                "spec_ref": "23 05 00", "drawing_ref": None},
    "RFI-110": {"rfi_id": "RFI-110", "subject": "Gypsum control joint spacing",
                "status": "open", "location": "Level 6, corridor",
                "spec_ref": "09 29 00", "drawing_ref": None},
    "RFI-111": {"rfi_id": "RFI-111", "subject": "VAV box air supply source",
                "status": "open", "location": "Level 6, east wing",
                "spec_ref": None, "drawing_ref": "M-301"},
    "RFI-112": {"rfi_id": "RFI-112", "subject": "Conductor upsizing for long branch runs",
                "status": "open", "location": "Level 6, electrical room",
                "spec_ref": "26 05 19", "drawing_ref": None},
}

# -- submittals -------------------------------------------------------------
# List view says SUB-022 is pending_review; the detail record says
# approved (imperfection #2: the list projection is stale).
SUBMITTAL_LIST_ROWS = [
    {"submittal_id": "SUB-018", "title": "Concrete mix design, 4,000 psi",
     "status": "approved", "spec_ref": "03 30 00"},
    {"submittal_id": "SUB-022", "title": "Firestop systems, listed assemblies",
     "status": "pending_review", "spec_ref": "07 84 00"},
]
SUBMITTAL_DETAILS = {
    "SUB-018": {"submittal_id": "SUB-018", "title": "Concrete mix design, 4,000 psi",
                "status": "approved", "spec_ref": "03 30 00"},
    "SUB-022": {"submittal_id": "SUB-022", "title": "Firestop systems, listed assemblies",
                "status": "approved", "spec_ref": "07 84 00"},
}

# -- daily logs ---------------------------------------------------------------
# DL-2026-12-03 is missing its manpower count (imperfection #3).
DAILY_LOGS = {
    "DL-2026-12-02": {"log_id": "DL-2026-12-02", "date": "2026-12-02",
                      "weather": "clear, 41F", "manpower": 38,
                      "notes": "Deck pour, Level 6 east."},
    "DL-2026-12-03": {"log_id": "DL-2026-12-03", "date": "2026-12-03",
                      "weather": "rain, 38F", "manpower": None,
                      "notes": "Interior framing, shaft S2."},
}
