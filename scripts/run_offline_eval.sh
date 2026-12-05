#!/usr/bin/env bash
# Offline proof (build plan section 4.6): re-run the reliability
# eval with networking blocked at the socket layer, then diff the
# results against the committed online run. Pass = byte-identical
# results and zero attempted external calls (the harness logs every
# blocked attempt; any attempt fails this script even if the scores
# match).
set -euo pipefail
cd "$(dirname "$0")/.."
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export RELIABILITY_NET_LOG="$TMP/net.log"
.venv/bin/python scripts/offline_harness.py --out "$TMP/results.json"
diff eval/reliability_results.json "$TMP/results.json"
if [ -s "$RELIABILITY_NET_LOG" ]; then
  echo "FAIL: external network calls were attempted:" >&2
  cat "$RELIABILITY_NET_LOG" >&2
  exit 1
fi
echo "offline proof OK: byte-identical results, zero attempted external calls"
