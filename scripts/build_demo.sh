#!/usr/bin/env bash
# Build the GitHub Pages demo: export the data snapshot from real
# backend runs, then build the frontend into docs/ with base "./" so
# it works under the Pages subpath without the API running.
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/python eval/run_eval.py >/dev/null
.venv/bin/python eval/run_construction_eval.py >/dev/null
.venv/bin/python eval/run_reliability_eval.py >/dev/null
.venv/bin/python eval/run_dialog_eval.py >/dev/null
.venv/bin/python eval/run_otel_eval.py >/dev/null
.venv/bin/python scripts/export_snapshot.py
cd frontend
npm install --silent
npm run build
echo "demo built into docs/"
