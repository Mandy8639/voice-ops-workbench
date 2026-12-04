"""Exports the dashboard snapshot from real backend runs.

Writes frontend/src/snapshot.json (bundled fallback the app imports)
and frontend/public/snapshot.json (served next to the built site).
Run via scripts/build_demo.sh, or directly:
    .venv/bin/python scripts/export_snapshot.py
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from voice_ops.api import build_snapshot  # noqa: E402


def main() -> None:
    snap = build_snapshot()
    raw = json.dumps(snap, indent=1)
    for dest in (ROOT / "frontend" / "src" / "snapshot.json",
                 ROOT / "frontend" / "public" / "snapshot.json"):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(raw)
    print(f"snapshot exported ({len(raw)} bytes)")


if __name__ == "__main__":
    main()
