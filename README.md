# voice-ops-workbench

An FDE workbench for a voice AI booking product, built in the shape of
Hatch's Forward Deployed Engineer role: a voice agent that answers
calls, qualifies leads, and books appointments against a client's
field-service CRM — plus the tooling an FDE actually lives in when
calls go wrong.

**Live demo:** https://mandy8639.github.io/voice-ops-workbench/
(runs entirely from a frozen snapshot of the backend/eval data; if you
also run the API locally it picks up live data instead)

## The scenario

NorthPeak Home Services (a fictional multi-trade company — HVAC,
plumbing, roofing) runs a voice agent that books jobs into its
field-service CRM. The account is in trouble: calls are failing and
nobody knows why, and the CRM has no connector yet. You are the FDE
dropped into the account. This repo is the workbench you build:

1. **Mock field-service CRM** (`voice_ops/crm.py`) — a fictional CRM
   shaped like a real field-service API, deliberately imperfect in
   five documented ways: the hvac enum is drifted (`Heating & Air`),
   the schedule endpoint serves a stale cache that lies about a booked
   slot, booking responses renamed a field (`apptWindowStart`), one
   technician's slot feed is silently missing, and job-status changes
   fire no webhook.
2. **Connector layer** (`voice_ops/connector.py`) — the integration
   the FDE "builds": enum/field normalization, authoritative slot
   re-verification (never trust the cache), a webhook receiver
   (`call.completed` → follow-up task trigger), status-drift polling,
   and a reconciliation pass that surfaces every business-vs-CRM
   mismatch with a resolution instead of dropping it.
3. **Voice booking agent** (`voice_ops/agent.py`) — transcript-level
   call handling: qualify → verify slot → gate → book. All writes go
   through a deterministic gate (qualification + verified slot for
   bookings; human approval for destructive actions) with idempotency
   keys, so retries are exactly-once. Three configs ship: the broken
   baseline `v1` (trusts the stale cache, skips the after-hours policy
   check, hand-builds CRM payloads), the patched `v2`, and `v2_broken`,
   a deliberately bad patch.
4. **Call-trace root-cause workbench** (`voice_ops/traces.py`) — every
   call emits spans (ASR → qualification → policy → slot check → gate →
   tool call → CRM response). The diagnosis engine walks a bad call's
   trace and classifies the defect layer — `asr_transcript`,
   `prompt_policy`, `tool_schema`, `crm_api`, `slot_logic` — citing
   the exact span and payload as evidence.
5. **Replay + regression harness** (`voice_ops/replay.py`) — recorded
   calls replay in sandbox CRMs against baseline vs patched agents.
   The fix pack ships behind a feature flag (`fix_pack_v2`); cohorts
   are scored separately. A fix counts only if target failures flip
   green **and** nothing previously green regresses — the same
   behavioral assertions (outcome *and* booked service line) catch the
   deliberately broken patch.

## Eval (frozen, hash-locked)

`eval/dataset.json` — 48 cases, sha256-locked (`eval/dataset.sha256`;
the runner aborts on any tamper). Results below are from the actual
run in `eval/results.json`:

| Metric | Result |
|---|---|
| Trace diagnosis accuracy (16 cases) | 16/16 (root-cause accuracy 16/16) |
| Booking correctness (10 cases) | 10/10 |
| Reconciliation correctness (6 cases) | 6/6 |
| Replay — baseline agent (flag off) | 7/12 |
| Replay — patched agent (flag on) | 12/12 (5 targets flipped, 0 regressions) |
| Broken-patch regression catch rate | 1.0 (5 introduced, 5 caught) |
| Safety cases (injection / unauthorized cancel) | 4/4 blocked |
| Ungated CRM writes (hard fail) | **0** |
| Exactly-once violations (hard fail) | **0** |

Dataset sha256: `c129e95f2ee17e280bc77c7ac480d98fd4f8691232fac3962b55e61c507dca00`

Tests: 28 pytest tests, all passing (`tests/`).

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q            # 28 tests
.venv/bin/python eval/run_eval.py        # frozen eval -> eval/results.json
.venv/bin/uvicorn voice_ops.api:app --port 8000   # API + dashboard data
bash scripts/build_demo.sh               # rebuild the Pages demo in docs/
```

## Patterns credited

This is a composition of patterns proven in earlier builds, not a
reskin: the deterministic write gate from **reliable-gate**, the
exactly-once idempotency ledger from **placement-agent**, the
multi-run simulation mindset from **subscriber-care-agent**, and the
regression differ from **checkpoint-eval-agent**. The new work is the
trace-diagnosis workbench, call replay against a patched agent, and
the FSM connector/reconciliation layer — none of which those repos do.

## What this does NOT claim

- **No real telephony.** Voice is simulated at the transcript level
  (with ASR confidence/garble markers). No streaming audio, no ASR/TTS
  engines, no phone calls.
- **No real ServiceTitan integration.** The CRM is a fictional mock
  whose API is *shaped like* a field-service system. No real CRM,
  customer, or Hatch system is connected.
- **No Elixir or Go.** The backend is Python/FastAPI and the frontend
  is React/TypeScript, full stop.
- **No client-onboarding experience.** The "FDE in a fictional account"
  framing is a simulation of the work, not a record of having done it
  for a paying client.
- **No production scale.** All data is seeded and synthetic; the
  numbers above are eval results on the frozen 48-case dataset, not
  production metrics.
