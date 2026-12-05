"""Regenerate FIELD_FINDINGS.md from the frozen reliability store.

FIELD_FINDINGS.md is a generated artifact of the frozen traffic
(see voice_ops/findings.py): this script seeds the store exactly
as the eval runner does, renders the document, and writes it to
the repo root. The eval runner compares its own in-run rendering
against the committed file — a mismatch fails the run, so a
hand-edited findings document is treated like tampering.
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from voice_ops.findings import render_findings  # noqa: E402
from voice_ops.reliability_workflow import seed_store  # noqa: E402


def main() -> None:
    dataset = json.loads((ROOT / "eval" / "reliability_dataset.json")
                         .read_text())
    conn, _workflow, _records = seed_store(dataset)
    doc = render_findings(conn)
    (ROOT / "FIELD_FINDINGS.md").write_text(doc)
    print(f"FIELD_FINDINGS.md regenerated ({len(doc)} bytes)")


if __name__ == "__main__":
    main()
