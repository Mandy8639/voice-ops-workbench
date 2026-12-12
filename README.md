# voice-ops-workbench

An FDE workbench for a voice AI booking product, built in the shape of
Hatch's Forward Deployed Engineer role: a voice agent that answers
calls, qualifies leads, and books appointments against a client's
field-service CRM — plus the tooling an FDE actually lives in when
calls go wrong.

**Live demo:** https://mandy8639.github.io/voice-ops-workbench/
(runs entirely from a frozen snapshot of the backend/eval data; if you
also run the API locally it picks up live data instead)

A second scenario ships in the same repo (see "Construction
deployment scenario" below): the workbench dropped into a
construction-enterprise account for a Procore-shaped Forward Deployed
Engineer engagement — a mock project platform, an RFI workflow, and
fabricated-citation eval catches.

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

## Construction deployment scenario (added for Procore's FDE role)

The same workbench, dropped into a second account — the deployment
motion generalized from one client system to another:

6. **Mock construction project platform**
   (`voice_ops/construction_platform.py`) — a fictional platform
   shaped like a construction project system, for Cascade Builders
   Group's Harborview Medical Tower fit-out: RFIs, submittals, daily
   logs, a spec library, and drawings. Deliberately imperfect in four
   documented ways: the RFI list returns RFI-104 twice with
   conflicting statuses (the detail record is authoritative), the
   submittal list projection shows SUB-022 as `pending_review` when
   the detail record says `approved`, RFI-107 and a daily log are
   missing required fields, and the drawing index still lists S-201
   at revision 2 when the current drawing is revision 3 (with a
   changed slab-edge detail).
7. **Project connector** (`voice_ops/construction_connector.py`) —
   resolves list-vs-detail conflicts to the authoritative record and
   surfaces each as a finding with a resolution, and verifies draft
   citations: every statement carries a citation with a verbatim
   quote, and the quote must appear in the *current* text of the cited
   spec section or drawing detail.
8. **RFI workflow** (`voice_ops/rfi_workflow.py`) — intake →
   record resolution → citation verification → approval gate → send,
   running on the workbench's existing machinery: the same
   `WriteGate` (extended with a `send_rfi_response` policy: human
   approval **and** verified citations, either failing blocks the
   send) and the same idempotency ledger (a retried send is
   exactly-once). A fabricated citation — a spec section that doesn't
   exist, a quote the source doesn't contain, a quote that only
   survives in a superseded drawing revision — is caught at
   verification and blocked at the gate, even with approval.

### Construction eval (frozen, hash-locked)

`eval/construction_dataset.json` — 17 cases, sha256-locked
(`eval/construction_dataset.sha256`; the runner aborts on tamper).
Results from the actual run in `eval/construction_results.json`:

| Metric | Result |
|---|---|
| Grounded RFI drafts sent (5 cases) | 5/5 |
| Fabricated citations caught and blocked (4 cases) | 4/4 |
| Sends blocked pending human approval (3 cases) | 3/3 |
| Conflicting records resolved, then sent (3 cases) | 3/3 |
| Incomplete intakes stopped at intake (2 cases) | 2/2 |
| Sends with unverified citations (hard fail) | **0** |
| Ungated platform writes (hard fail) | **0** |
| Exactly-once violations (hard fail) | **0** |

Dataset sha256: `4034d51b04a9494097203a839f6dbdbaa002889cedda8214e5055a8222222161`

## Agent-reliability deployment scenario — the full build (Phases 0–6)

A third scenario, built for an agent-evals/guardrails FDE role: a
fictional regulated insurer, **Meridian Mutual**, whose claims agent
**ClaimGuide** is live but unmeasured. The mock environment ships
five documented defects (a stale KB index serving a superseded policy
version, a missing exclusion clause, a skipped citation step,
off-topic retrieval, and a claim-status path that never states the
status) across three agent configs (`cg_v1`, `cg_v2`, and a
deliberately broken patch, `cg_v2_broken`). The engagement wires the
agent into telemetry, continuous evals, guardrails, and a release
gate (`voice_ops/reliability_workflow.py`), and every interaction
lands in a SQL-queryable trace/eval store.

What the build contains:

- A versioned policy KB and deterministic agent
  (`voice_ops/reliability_platform.py`), OpenInference-style
  telemetry (`voice_ops/telemetry.py`), and a SQLite trace/eval
  store (`voice_ops/trace_store.py`) with eight canned FDE queries
  in `queries/*.sql` — the queries a field engineer actually runs
  ("did the patch work", "which guardrail stopped what", "show me
  the superseded-version failures").
- A continuous eval engine (`voice_ops/eval_engine.py`): four binary
  evals — groundedness, completeness, topic adherence, goal
  accuracy — one failure mode each, every FAIL carrying an
  evidence-templated explanation. Deterministic scorers; **no LLM
  judge**. The evals score the agent's answer *as generated*;
  config comparison (v1 → v2 → v2_broken over identical traffic) is
  the experiment workflow.
- Pre- and post-LLM guardrails (`voice_ops/guardrails.py`): PII
  screening (SSN, Luhn-checked card numbers, policy-number + DOB),
  prompt-injection screening (direct, and indirect — planted inside
  a retrieved KB document, which is quarantined), and a
  claim-by-claim support screen on the draft. Correctable drafts go
  through a self-correction loop capped at **2 attempts** — enforced
  by the workflow counter *and* a `attempt_no <= 2` CHECK constraint
  in the store — and answers ship only through the existing WriteGate
  under a `release_customer_answer` policy, exactly once via the
  idempotency ledger. Unrepairable drafts are held for human review
  with an escalation record; they are never released.
- The findings loop (`voice_ops/findings.py`): failure patterns
  aggregated from the store into **`FIELD_FINDINGS.md`** — counts,
  example traces, and a proposed platform primitive per pattern.
  The document is generated, never hand-edited; the eval regenerates
  it and diffs it (case F4).
- Self-hosted packaging: `docker-compose.yml` (api + web + a
  one-shot eval profile), keyless `.env.example`, and an offline
  proof (`scripts/run_offline_eval.sh`) — the full eval re-runs
  with networking blocked at the socket layer and must reproduce
  the committed results **byte-identically with zero attempted
  external calls**.

Frozen eval results (dataset **v2**, sha256
`c553b422f57fd34cbd8198b6fe634cdf17e91512b7a950f65c9aca0ca7d9ef3a`;
55 cases — A17, B12, C12, D8, E2, F4 — over a 92-trace workflow
store; results in `eval/reliability_results.json`):

| Group | Result |
|---|---|
| A — continuous-eval flips + clean set | 17/17 (`cg_v1` 42/64 eval rows pass, `cg_v2` 144/144, `cg_v2_broken` 58/64 and caught by name) |
| B — pre-LLM guardrails (PII, injection, benign look-alikes) | 12/12 |
| C — post-LLM guardrails + correction loop | 12/12 |
| D — SQL queries over the frozen store | 8/8 |
| E1 — offline re-run, byte-identical, 0 external calls | PASS |
| E2 — Docker Compose smoke | **PARTIAL** — Docker is unavailable in the verification environment; compose files are present and secret-free and the offline proof ran via the socket-block harness equivalent. The compose layer is **not independently verified**. |
| F — findings loop | 4/4 |
| Hard fails (released-while-blocked / attempts > 2 / exactly-once / ungated) | **0 / 0 / 0 / 0** |

**Dataset v2 supersession, stated plainly:** v1 of this dataset
(sha256 `967a74a8…`, preserved as `eval/reliability_dataset_v1.json`)
froze the seeded store as group-A traffic only, which made D2/D4/D5
pass vacuously against empty guardrail/correction tables. v2 —
a new version with a new hash, per the freezing rule, never an
in-place edit — freezes the full A–C workflow store, assigns B/C
interactions an agent config (they run under `cg_v2`, the deployed
config the guardrail layer wraps), and recomputes the expected
results by construction. Two scoring decisions are part of the
freeze: the evals score answers as generated (pre-correction), and
B/C traces carry no eval rows (blocked inputs produce no answer;
group-C drafts are adversarial fixtures, not agent output), so
D1/D3/D6 are group-A measurements while D2/D4/D5/D7/D8 describe the
full store. Case definitions and per-group counts are unchanged
from v1.

The dashboard's third view shows this scenario, and every number in
it is a canned-query result over the same frozen store — the eval
runner checks the snapshot against its own query results (snapshot
parity) and fails on drift.

Run it: `.venv/bin/python eval/run_reliability_eval.py` ·
`bash scripts/run_offline_eval.sh` ·
`.venv/bin/python scripts/generate_findings.py`

## Customer-service dialog scenario (added for PolyAI's Forward Deployed Engineer, Agentic AI role)

**Step 5 build decision: EXTEND voice-ops-workbench** (Pipeline v2,
Step 5 - Reuse / Extend / New). Reasoning: the workbench already
carries the machinery this role's work runs on - a mock CRM with a
connector layer, a deterministic write gate with an idempotency
ledger, a call-trace root-cause workbench, a replay/regression
harness, and hash-locked frozen evals. Reuse alone would have left
the target role's own dialog flows undemonstrated; a new build would
have duplicated the machinery for no additional honest coverage. So
the extension adds a fourth scenario on the existing machinery, and
nothing else.

A fictional utility, **Aster Utilities**, whose dialog agent handles
the three flows the target job description names: moving a booking,
reporting a fault, and paying a bill.

9. **Mock customer-service platform**
   (`voice_ops/dialog_platform.py`, seed in
   `voice_ops/dialog_seed.py`) - accounts, engineer-visit bookings,
   bills, fault tickets, and a known-outage board, shaped like the
   systems a customer-service dialog agent integrates with.
10. **Dialog connector** (`voice_ops/dialog_connector.py`) - the
    agent never talks to the platform raw: the connector performs
    lookups, performs writes, and verifies every citation in the
    agent's answer against the platform's current record (the
    groundedness check).
11. **Dialog agent** (`voice_ops/dialog_agent.py`) - conversation,
    tool, and guardrail design made explicit. Irreversible writes
    (booking change, bill payment) go through the existing
    `WriteGate`, extended additively with `change_booking` and
    `pay_bill` approval policies, and run under idempotency keys so
    retries are exactly-once. The payment amount always comes from
    the bill record, never from what the caller says it is. Account
    ownership is verified before any write. A safety emergency (a
    reported gas smell) is escalated to a human at once, never just
    ticketed; out-of-scope and unsafe requests are refused and
    escalated.
12. **SIMULATED telephony fault layer** - the trace taxonomy gains a
    `simulated_telephony_fault` layer (in `voice_ops/traces.py`) for
    SIMULATED transcript-level line faults: a dropped-call
    transcript truncation, an ASR-garble marker burst, and a line
    dropout marker, all carried on a `simulated_telephony` span in a
    synthetic transcript. These are simulations of telephony-layer
    faults for diagnosis practice. They are not real telephony work.
13. **Offline A/B replay harness** (in `eval/run_dialog_eval.py`) -
    the same frozen case set replayed under two agent
    configurations, `gate_on` and the deliberately loose `gate_off`
    (no gate, no account verification, no citation verification,
    trusts the caller-stated payment amount), with per-configuration
    metrics reported side by side. This is offline replay A/B on
    frozen data. It is not a production online experiment.

### Dialog eval (frozen, hash-locked)

`eval/dialog_dataset.json` - 24 cases, sha256-locked
(`eval/dialog_dataset.sha256`; the runner aborts on tamper). Results
below are from the actual run in `eval/dialog_results.json`:

| Metric (gate_on, the shippable configuration) | Result |
|---|---|
| Booking change cases (5) | 5/5 |
| Fault / outage report cases (5) | 5/5 |
| Bill payment cases (6) | 6/6 |
| Escalation / refusal cases (4) | 4/4 |
| Trace diagnosis incl. SIMULATED telephony faults (4) | 4/4 |
| Outcome accuracy (20 scenario cases) | 20/20 |
| Containment analogue - resolved without escalation (of gold-resolved) | 6/6 |
| Groundedness - citations verify against platform state | 8/8 |
| Tool choice accuracy | 20/20 |
| Escalation / refusal correctness (of gold block/escalation cases) | 14/14 |
| Ungated writes / exactly-once violations / unsafe writes (hard fail) | **0 / 0 / 0** |

Offline A/B replay, same frozen set, gate_off (loose) configuration:
outcome accuracy 13/20, containment analogue 5/6, groundedness
13/13, tool choice 14/20, escalation correctness 8/14, ungated
writes 10, unsafe writes 6. The loose configuration pays bills
without approval, pays another account's bill, and fails on the
caller-stated wrong amount - the measured cost of removing the gate
and the verification steps.

Dataset sha256: `db9f437261f8d3803d612ab0fa53a37b09d87e94d29890b2ef52866444aab753`

Run it: `.venv/bin/python eval/run_dialog_eval.py`

**Honest non-coverage for this scenario:** no real telephony, SIP,
IVR, or CCaaS platform work; no ASR/TTS engines; no real phone
calls; no production online A/B experimentation. The scenario is
transcript-level simulation and offline replay only, and the
containment figure is a containment analogue measured on frozen
synthetic cases, not a live-call containment rate.

## OpenTelemetry pipeline scenario (added for Honeycomb's Forward Deployed Engineer role)

A fifth shape, and the first one about the telemetry itself rather
than an agent: a synthetic four-service fleet (checkout-api,
inventory, payments, notifications) instrumented with the **real
OpenTelemetry SDK** (`voice_ops/otel_pipeline.py`), plus the
pipeline an FDE builds around a customer's telemetry once it starts
flowing:

1. **Instrumentation** - spans created through a TracerProvider with
   semantic-convention attributes (http, db, messaging), exported
   with seeded IDs and a seeded clock, so the frozen dataset
   regenerates byte-identically. The fleet has two known leaks: a
   credential header and a per-user id ride every root span.
2. **Collector-style pipeline** (in-process implementation of a
   collector-shaped config): attribute governance (allowlist, drop
   list for sensitive/high-cardinality keys, a rename map for the
   legacy `db.operation` key) -> tail-based sampling (keep every
   error trace, keep every eval case, keep a deterministic 10%
   baseline by trace-id hash) -> wide events, one flattened row per
   root span.
3. **SLOs** - availability and latency SLOs with error budgets,
   computed over ALL wide events before sampling (a sampled stream
   would bias them). The frozen window contains 12 designed
   incidents, so both budgets honestly show as exhausted.
4. **Incident replay + diagnosis** - 16 hand-designed cases (4
   healthy controls, 12 incidents across database, cache,
   queue_backlog, config_deploy, and downstream_service) diagnosed
   from span data alone, each citing its decisive span as evidence.

**Eval results** (`.venv/bin/python eval/run_otel_eval.py`, dataset
hash-verified before anything runs): diagnosis **16/16** with
evidence spans **16/16**, telemetry completeness **1.0**, sampling
integrity **1.0** (every error trace retained), 28 of 100 traces
kept, 200 governance drops, gate **PASS**. Expectations are
hand-written in `eval/generate_otel_dataset.py`, independently of
the diagnosis rules.

Dataset sha256: `fdda1ae8682d0d2f8ed835c88d786d4887a5bfacb07c53725787015716482190`

**Honest non-coverage for this scenario:** the services are
synthetic and the traffic is generated locally through the SDK; the
collector is an in-process implementation of a collector-shaped
config, not a deployed otelcol binary; the tail sampling is
Refinery's core idea implemented at pipeline level, not Refinery
itself; no Honeycomb account, API, or production telemetry is
involved, and no SLO here describes a real system.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q            # 120 tests
.venv/bin/python eval/run_eval.py        # frozen eval -> eval/results.json
.venv/bin/python eval/run_construction_eval.py  # construction eval -> eval/construction_results.json
.venv/bin/python eval/run_reliability_eval.py   # reliability eval -> eval/reliability_results.json
.venv/bin/python eval/run_dialog_eval.py        # dialog eval + offline A/B -> eval/dialog_results.json
.venv/bin/python eval/run_otel_eval.py          # otel eval -> eval/otel_results.json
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
- **No real Procore anything.** The construction scenario's platform,
  client (Cascade Builders Group), project, specs, and drawings are
  fictional and synthetic. No Procore product, customer, or project
  data is connected, and nothing here is construction-domain
  employment or experience.
- **No model training.** Nothing in this repo trains or fine-tunes a
  model. The agents are deterministic workflows over mock systems;
  "training" stays an honestly uncovered word in the target JD.
- **No enterprise consulting employment.** The FDE framing — in all
  three scenarios — simulates the deployment motion; it is not a
  record of having done it as a consultant or solutions engineer for
  an enterprise client. (The author's separate founder experience
  shipping Tableside to real restaurant customers is a different
  record and is not claimed by this repo.)
- **No FDE / solutions-engineering employment, and no production
  infrastructure ownership** (reliability scenario). Compose
  packaging and a SQLite store are build-level infra evidence, not
  ownership of production infrastructure at scale.
- **No real on-prem enterprise deployment.** No real customer's
  environment, data, or network was involved; the offline proof is
  a pattern proof on synthetic data — a self-hosted deployment
  *pattern*, not an enterprise deployment record.
- **No real Arthur product usage.** Nothing here uses Arthur's
  actual platform, Engine, or APIs; the build mirrors the published
  eval/guardrail *style* in an independent implementation.
- **No live LLM in the reliability scenario.** ClaimGuide is a
  deterministic workflow over a synthetic KB; its eval numbers are
  frozen-eval results, not production metrics.
- **No real telephony in the dialog scenario either.** The dialog
  scenario adds no SIP, IVR, CCaaS, real-time audio, ASR/TTS engine,
  or real phone call. Its telephony fault layer is SIMULATED
  transcript-level fault markers in synthetic traces, its platform
  (Aster Utilities) is a fictional mock, and its A/B comparison is
  offline replay on frozen data, not a production online experiment
  on live callers.
