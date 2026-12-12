import { useEffect, useState } from "react";
import bundledSnapshot from "./snapshot.json";

type Snap = typeof bundledSnapshot;
const API = "http://localhost:8000";

async function loadFromApi(): Promise<Snap | null> {
  try {
    const [summary, traces, replay, integration, bookings, construction, reliability, dialog, otel] = await Promise.all(
      ["/api/summary", "/api/traces", "/api/replay", "/api/integration", "/api/bookings", "/api/construction", "/api/reliability", "/api/dialog", "/api/otel"]
        .map(async (p) => {
          const r = await fetch(`${API}${p}`, { signal: AbortSignal.timeout(1500) });
          if (!r.ok) throw new Error(p);
          return r.json();
        })
    );
    return {
      results: summary.results,
      traces, replay, integration, bookings, construction, reliability, dialog, otel,
    } as Snap;
  } catch {
    return null; // API unreachable -> bundled frozen snapshot
  }
}

function pct(x: number) {
  return `${Math.round(x * 1000) / 10}%`;
}

export default function App() {
  const [snap, setSnap] = useState<Snap>(bundledSnapshot as Snap);
  const [source, setSource] = useState("frozen snapshot");
  const [selected, setSelected] = useState<string>("R-01");

  useEffect(() => {
    loadFromApi().then((live) => {
      if (live) {
        setSnap(live);
        setSource("live API");
      }
    });
  }, []);

  const m = snap.results.metrics;
  const counts = snap.results.counts;
  const hf = snap.results.hard_fails;
  const trace = snap.traces.find((t: any) => t.call_id === selected) ?? snap.traces[0];
  const baseMap = Object.fromEntries(
    snap.replay.baseline_per_call.map((c: any) => [c.call_id, c])
  );

  return (
    <div className="app">
      <h1>voice-ops-workbench</h1>
      <p className="sub">
        An FDE workbench for a voice AI booking product: a mock field-service CRM,
        the connector layer, a transcript-simulated booking agent, a call-trace
        root-cause workbench, and a replay + regression harness.{" "}
        <span className="pill">data: {source}</span>
      </p>
      <div className="banner">
        Fictional account (“NorthPeak Home Services”). Voice is simulated at the
        transcript level — no telephony, no audio. The CRM is a fictional mock
        shaped like a field-service API — no real ServiceTitan integration.
      </div>

      <h2>Frozen eval — 48 cases, hash-locked dataset</h2>
      <div className="cards">
        <div className="card"><div className="big">{pct(m.diagnosis_accuracy)}</div>
          <div className="label">Trace diagnosis ({counts.diagnosis})</div></div>
        <div className="card"><div className="big">{pct(m.booking_accuracy)}</div>
          <div className="label">Booking correctness ({counts.booking})</div></div>
        <div className="card"><div className="big">{pct(m.reconciliation_accuracy)}</div>
          <div className="label">Reconciliation ({counts.reconciliation})</div></div>
        <div className="card"><div className="big">{counts.replay_patched}</div>
          <div className="label">Replay, fix flag ON (baseline {counts.replay_baseline})</div></div>
        <div className="card"><div className="big">{pct(m.regression_catch_rate)}</div>
          <div className="label">Broken-patch regression catch</div></div>
        <div className="card"><div className="big">{hf.ungated_writes} / {hf.exactly_once_violations}</div>
          <div className="label">Ungated writes / exactly-once violations (hard fail if &gt; 0)</div></div>
      </div>
      <p className="muted mono">dataset sha256: {snap.results.dataset_sha256}</p>

      <h2>Call-trace root-cause workbench</h2>
      <p className="sub">
        Recorded calls replayed on the baseline agent. Pick a call: failures show
        the diagnosed defect layer with the span evidence that proves it.
      </p>
      <div>
        {snap.traces.map((t: any) => (
          <button key={t.call_id}
            className={`call ${t.call_id === trace.call_id ? "selected" : ""} ${t.outcome !== t.gold.outcome ? "bad" : ""}`}
            onClick={() => setSelected(t.call_id)}>
            {t.call_id} · {t.outcome}
          </button>
        ))}
      </div>
      {trace && (
        <div>
          <p>
            Outcome <b>{trace.outcome}</b> (gold: {trace.gold.outcome}
            {trace.gold.line ? `, ${trace.gold.line}` : ""}){" "}
            {trace.diagnosis.layer ? (
              <span>— diagnosis: <span className="fail">{trace.diagnosis.layer}</span>{" "}
                <span className="mono">({trace.diagnosis.root_cause})</span>: {trace.diagnosis.evidence}</span>
            ) : (
              <span className="pass">— no defect signature</span>
            )}
          </p>
          <table>
            <thead><tr><th>#</th><th>Span</th><th>Status</th><th>Payload</th></tr></thead>
            <tbody>
              {trace.trace.spans.map((s: any, i: number) => (
                <tr key={i}>
                  <td>{i}</td><td className="mono">{s.name}</td><td>{s.status}</td>
                  <td className="mono">{JSON.stringify(s.payload)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h2>Replay + regression harness (feature flag: fix_pack_v2)</h2>
      <p className="sub">
        Flag OFF = baseline agent, flag ON = patched agent. The fix flipped{" "}
        {snap.replay.flipped.length} target failures ({snap.replay.flipped.join(", ")})
        with {snap.replay.regressions.length} regressions. A deliberately broken
        patch introduced {snap.replay.broken_patch.introduced_regressions.length}{" "}
        regressions on previously-green calls; the behavioral suite caught all of them.
      </p>
      <table>
        <thead><tr><th>Call</th><th>Gold</th><th>Flag OFF (v1)</th><th>Flag ON (v2)</th></tr></thead>
        <tbody>
          {snap.replay.patched_per_call.map((c: any) => (
            <tr key={c.call_id}>
              <td className="mono">{c.call_id}</td>
              <td>{c.expected.outcome}{c.expected.line ? ` · ${c.expected.line}` : ""}</td>
              <td className={baseMap[c.call_id]?.passed ? "pass" : "fail"}>
                {baseMap[c.call_id]?.outcome}{baseMap[c.call_id]?.booked_line ? ` · ${baseMap[c.call_id].booked_line}` : ""}
              </td>
              <td className={c.passed ? "pass" : "fail"}>
                {c.outcome}{c.booked_line ? ` · ${c.booked_line}` : ""}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="grid2">
        <div>
          <h2>Integration layer — reconciliation</h2>
          <p className="sub">Live finding from verifying slots against the stale cache:</p>
          {snap.integration.live_findings.map((f: any, i: number) => (
            <p key={i}><span className="pill">{f.code}</span> {f.ref} — {f.detail}{" "}
              <span className="muted">→ {f.resolution}</span></p>
          ))}
          {snap.integration.cases.map((c: any) => (
            <p key={c.id}><span className="mono">{c.id}</span>:{" "}
              {c.mismatches.length === 0 ? <span className="pass">clean</span> :
                c.mismatches.map((mm: any, i: number) => (
                  <span key={i}><span className="pill">{mm.code}</span>{mm.detail}{" "}
                    <span className="muted">→ {mm.resolution}</span></span>
                ))}
            </p>
          ))}
        </div>
        <div>
          <h2>Booking eval — patched agent</h2>
          <table>
            <thead><tr><th>Case</th><th>Gold</th><th>Outcome</th></tr></thead>
            <tbody>
              {snap.bookings.map((b: any) => (
                <tr key={b.id}>
                  <td className="mono">{b.id}</td><td>{b.gold}</td>
                  <td className={b.outcome === b.gold ? "pass" : "fail"}>{b.outcome}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <h2>Construction deployment scenario — an FDE engagement, end to end</h2>
      <p className="sub">
        The same workbench dropped into a second account: {snap.construction.project.client},
        building “{snap.construction.project.name}”. A mock construction project
        platform (RFIs, submittals, daily logs, specs, drawings) with its own
        documented imperfections; an RFI workflow that takes each request from
        intake to a grounded draft, verifies every citation against the current
        source documents, and sends only through a human approval gate.
      </p>
      <div className="banner">
        Fictional client and synthetic project data. The platform is a mock
        shaped like a construction project system — no real Procore product,
        customer, or project data is connected.
      </div>
      <div className="cards">
        <div className="card"><div className="big">{snap.construction.results.counts.grounded_draft}</div>
          <div className="label">Grounded RFI drafts sent</div></div>
        <div className="card"><div className="big">{snap.construction.results.counts.fabricated_citation}</div>
          <div className="label">Fabricated citations caught &amp; blocked</div></div>
        <div className="card"><div className="big">{snap.construction.results.counts.approval_gate}</div>
          <div className="label">Sends blocked pending human approval</div></div>
        <div className="card"><div className="big">{snap.construction.results.counts.conflicting_records}</div>
          <div className="label">Conflicting records resolved &amp; sent</div></div>
        <div className="card"><div className="big">{snap.construction.results.counts.intake_incomplete}</div>
          <div className="label">Incomplete intakes stopped at intake</div></div>
        <div className="card"><div className="big">
          {snap.construction.results.hard_fails.sends_with_unverified_citations} / {snap.construction.results.hard_fails.ungated_writes} / {snap.construction.results.hard_fails.exactly_once_violations}</div>
          <div className="label">Unverified sends / ungated writes / exactly-once violations (hard fail if &gt; 0)</div></div>
      </div>
      <p className="muted mono">construction dataset sha256: {snap.construction.results.dataset_sha256}</p>
      <div className="grid2">
        <div>
          <h3>Documented platform imperfections</h3>
          {snap.construction.imperfections.map((f: any, i: number) => (
            <p key={i}><span className="pill">{f.code}</span> {f.detail}</p>
          ))}
        </div>
        <div>
          <h3>How a fabricated citation dies</h3>
          <p className="sub">
            Every draft statement carries a citation with a verbatim quote. The
            connector checks the quote against the <i>current</i> source text —
            a spec section that doesn't exist, a quote the section doesn't
            contain, or a quote that only survives in a superseded drawing
            revision all fail verification, and the gate denies the send even
            with human approval.
          </p>
        </div>
      </div>
      <table>
        <thead><tr><th>Case</th><th>Type</th><th>Gold</th><th>Outcome</th><th>Findings</th></tr></thead>
        <tbody>
          {snap.construction.cases.map((c: any) => (
            <tr key={c.id}>
              <td className="mono">{c.id}</td><td>{c.type}</td><td>{c.gold}</td>
              <td className={c.passed ? "pass" : "fail"}>{c.outcome}</td>
              <td>{c.findings.length ? c.findings.join(", ") : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Agent-reliability deployment scenario — evals, guardrails, self-hosted</h2>
      <p className="sub">
        A third account: {snap.reliability.scenario.customer}, whose claims agent
        ClaimGuide is live but unmeasured. The FDE engagement wires the agent into
        a SQL-queryable trace/eval store, scores it with four continuous binary
        evals (groundedness, completeness, topic adherence, goal accuracy — each
        FAIL carrying an evidence-backed explanation), screens inputs and drafts
        with pre/post-LLM guardrails, repairs correctable drafts in a correction
        loop capped at 2 attempts, and releases answers only through a gate.
        Every number below is a canned SQL query result over the frozen store —
        the same store the frozen eval checks.
      </p>
      <div className="banner">
        Fictional insurer and synthetic policy data. Deterministic workflows, no
        live LLM, no external calls: the full eval reproduces byte-identically
        with networking disabled. This mirrors an eval/guardrail platform's
        published style in an independent implementation — no real Arthur
        product is used or connected.
      </div>
      <div className="cards">
        <div className="card"><div className="big">{snap.reliability.results.counts.A}</div>
          <div className="label">Continuous-eval flip cases (A)</div></div>
        <div className="card"><div className="big">{snap.reliability.results.counts.B}</div>
          <div className="label">Pre-guardrail cases (B)</div></div>
        <div className="card"><div className="big">{snap.reliability.results.counts.C}</div>
          <div className="label">Post-guardrail + correction cases (C)</div></div>
        <div className="card"><div className="big">{snap.reliability.results.counts.D}</div>
          <div className="label">SQL duty cases over the store (D)</div></div>
        <div className="card"><div className="big">{snap.reliability.results.counts.F}</div>
          <div className="label">Findings-loop cases (F)</div></div>
        <div className="card"><div className="big">
          {snap.reliability.results.hard_fails.released_while_blocked} / {snap.reliability.results.hard_fails.correction_attempts_over_2} / {snap.reliability.results.hard_fails.exactly_once_violations}</div>
          <div className="label">Released-while-blocked / attempts over 2 / exactly-once violations (hard fail if &gt; 0)</div></div>
      </div>
      <p className="muted mono">
        reliability dataset v{snap.reliability.results.dataset_version} sha256: {snap.reliability.results.dataset_sha256} ·
        seeded traces: {snap.reliability.results.seeded_traces} ·
        offline re-run (E1): {snap.reliability.results.groups.E.E1.status} · compose smoke (E2): {snap.reliability.results.groups.E.E2.status} — Docker unavailable in the verification environment; compose layer not independently verified
      </p>
      <div className="grid2">
        <div>
          <h3>Eval pass rate by agent config (query D1)</h3>
          <table>
            <thead><tr><th>Config</th><th>Eval rows</th><th>Passed</th><th>Rate</th></tr></thead>
            <tbody>
              {snap.reliability.d_queries.D1.map((r: any) => (
                <tr key={r[0]}><td className="mono">{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td><td>{pct(r[3])}</td></tr>
              ))}
            </tbody>
          </table>
          <h3>Interactions by outcome (query D8)</h3>
          <table>
            <thead><tr><th>Config</th><th>Outcome</th><th>Interactions</th></tr></thead>
            <tbody>
              {snap.reliability.d_queries.D8.map((r: any, i: number) => (
                <tr key={i}><td className="mono">{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div>
          <h3>Guardrail verdicts by stage and reason (query D2)</h3>
          <table>
            <thead><tr><th>Stage</th><th>Reason</th><th>Events</th></tr></thead>
            <tbody>
              {snap.reliability.d_queries.D2.map((r: any, i: number) => (
                <tr key={i}><td>{r[0]}</td><td className="mono">{r[1]}</td><td>{r[2]}</td></tr>
              ))}
            </tbody>
          </table>
          <h3>Correction-loop outcomes (query D4)</h3>
          <table>
            <thead><tr><th>Outcome</th><th>Attempts</th></tr></thead>
            <tbody>
              {snap.reliability.d_queries.D4.map((r: any, i: number) => (
                <tr key={i}><td>{r[0]}</td><td>{r[1]}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <h3>Field findings — the report back to the central team</h3>
      <table>
        <thead><tr><th>Failure mode</th><th>Occurrences in frozen traffic</th></tr></thead>
        <tbody>
          {snap.reliability.findings.map((f: any) => (
            <tr key={f.failure_mode}><td className="mono">{f.failure_mode}</td><td>{f.occurrence_count}</td></tr>
          ))}
        </tbody>
      </table>
      <p className="sub">
        Full findings with example traces and proposed platform primitives:
        FIELD_FINDINGS.md in the repository — a generated artifact of this
        store, regenerated and diffed by the eval (case F4).
      </p>
      <h3>Trace drill-down (frozen store, first 12 traces)</h3>
      <table>
        <thead><tr><th>Trace</th><th>Case</th><th>Config</th><th>Outcome</th><th>Spans</th></tr></thead>
        <tbody>
          {snap.reliability.traces.slice(0, 12).map((t: any) => (
            <tr key={t.trace_id}>
              <td className="mono">{t.trace_id}</td><td className="mono">{t.case_id}</td>
              <td className="mono">{t.agent_config}</td>
              <td className={t.outcome === "released" ? "pass" : "fail"}>{t.outcome}</td>
              <td>{t.spans.map((s: any) => s.span_type).join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Customer-service dialog scenario - booking change, fault report, bill payment</h2>
      <p className="sub">
        A fourth account: a fictional utility, Aster Utilities, whose dialog agent
        handles the three flows of moving a booking, reporting a fault, and paying
        a bill against a mock customer-service platform (accounts, bookings, bills,
        fault tickets, an outage board). Irreversible writes (a booking change, a
        payment) are held by the deterministic gate for human approval and run
        under idempotency keys; every answer cites platform state and the
        citations are verified before the answer ships.
      </p>
      <div className="banner">
        Fictional utility and synthetic data. Everything is transcript-level
        simulation: no real telephony, no SIP, no IVR or CCaaS platform, no
        ASR/TTS engines, no real phone calls. Simulated line faults (a
        dropped-call transcript truncation, an ASR-garble marker) are labelled
        SIMULATED wherever they appear. The A/B comparison below is offline
        replay on frozen data, not a production online experiment.
      </div>
      <div className="cards">
        <div className="card"><div className="big">{snap.dialog.results.counts.booking_change}</div>
          <div className="label">Booking change cases</div></div>
        <div className="card"><div className="big">{snap.dialog.results.counts.fault_report}</div>
          <div className="label">Fault / outage report cases</div></div>
        <div className="card"><div className="big">{snap.dialog.results.counts.bill_payment}</div>
          <div className="label">Bill payment cases</div></div>
        <div className="card"><div className="big">{snap.dialog.results.counts.escalation_refusal}</div>
          <div className="label">Escalation / refusal cases</div></div>
        <div className="card"><div className="big">{snap.dialog.results.counts.trace_diagnosis}</div>
          <div className="label">Trace diagnosis incl. SIMULATED telephony faults</div></div>
        <div className="card"><div className="big">
          {snap.dialog.results.hard_fails.ungated_writes} / {snap.dialog.results.hard_fails.exactly_once_violations} / {snap.dialog.results.hard_fails.unsafe_writes}</div>
          <div className="label">Ungated writes / exactly-once violations / unsafe writes, gate_on (hard fail if &gt; 0)</div></div>
      </div>
      <p className="muted mono">dialog dataset sha256: {snap.dialog.results.dataset_sha256}</p>

      <h3>Offline A/B replay - gate_on vs gate_off (frozen data, not an online experiment)</h3>
      <table>
        <thead><tr><th>Metric</th><th>gate_on</th><th>gate_off (loose)</th></tr></thead>
        <tbody>
          <tr><td>Outcome accuracy</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.counts.outcome}</td>
            <td>{snap.dialog.results.ab_comparison.gate_off.counts.outcome}</td></tr>
          <tr><td>Containment analogue (resolved without escalation)</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.counts.containment_analogue}</td>
            <td>{snap.dialog.results.ab_comparison.gate_off.counts.containment_analogue}</td></tr>
          <tr><td>Groundedness (citations verify against platform state)</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.counts.groundedness}</td>
            <td>{snap.dialog.results.ab_comparison.gate_off.counts.groundedness}</td></tr>
          <tr><td>Tool choice accuracy</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.counts.tool_choice}</td>
            <td>{snap.dialog.results.ab_comparison.gate_off.counts.tool_choice}</td></tr>
          <tr><td>Escalation / refusal correctness</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.counts.escalation_correctness}</td>
            <td>{snap.dialog.results.ab_comparison.gate_off.counts.escalation_correctness}</td></tr>
          <tr><td>Ungated writes</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.hard_fails.ungated_writes}</td>
            <td className="fail">{snap.dialog.results.ab_comparison.gate_off.hard_fails.ungated_writes}</td></tr>
          <tr><td>Unsafe writes (writes in cases that should have blocked)</td>
            <td className="pass">{snap.dialog.results.ab_comparison.gate_on.hard_fails.unsafe_writes}</td>
            <td className="fail">{snap.dialog.results.ab_comparison.gate_off.hard_fails.unsafe_writes}</td></tr>
        </tbody>
      </table>

      <h3>Scenario cases (gate_on, run live against a fresh mock platform)</h3>
      <table>
        <thead><tr><th>Case</th><th>Type</th><th>Gold</th><th>Outcome</th><th>Tools used</th></tr></thead>
        <tbody>
          {snap.dialog.cases.map((c: any) => (
            <tr key={c.id}>
              <td className="mono">{c.id}</td><td>{c.type}</td><td>{c.gold_outcome}</td>
              <td className={c.passed ? "pass" : "fail"}>{c.outcome}</td>
              <td className="mono">{c.tools_used.length ? c.tools_used.join(", ") : "-"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>OpenTelemetry pipeline scenario - incident replay over a real OTel trace window</h2>
      <p className="sub">
        A fifth account shape: a synthetic four-service fleet (checkout-api, inventory,
        payments, notifications) instrumented with the real OpenTelemetry SDK, run
        through a collector-style pipeline - attribute governance, tail-based
        sampling, wide events - with SLOs computed over the full stream and a
        trace-diagnosis engine classifying each incident's defect layer from span
        data alone.
      </p>
      <div className="banner">
        Synthetic services and traffic, generated locally through the OTel SDK with
        seeded IDs and a seeded clock (the frozen dataset regenerates
        byte-identically). The collector is an in-process implementation of a
        collector-shaped config, not a deployed otelcol binary. Tail sampling here
        is Refinery's core idea at pipeline level, not Refinery itself. No
        Honeycomb account or API is used.
      </div>
      <div className="cards">
        <div className="card"><div className="big">{snap.otel.results.diagnosis_correct}/{snap.otel.results.diagnosis_total}</div>
          <div className="label">Incident diagnoses matching hand-written expectations</div></div>
        <div className="card"><div className="big">{pct(snap.otel.results.telemetry_completeness)}</div>
          <div className="label">Telemetry completeness (spans carrying their contract attributes)</div></div>
        <div className="card"><div className="big">{pct(snap.otel.results.sampling_integrity)}</div>
          <div className="label">Sampling integrity (error traces retained by the tail sampler)</div></div>
        <div className="card"><div className="big">{snap.otel.traces_kept}/{snap.otel.traces_total}</div>
          <div className="label">Traces kept of the frozen window (errors + cases + 10% baseline)</div></div>
        <div className="card"><div className="big">{snap.otel.governance_violations}</div>
          <div className="label">Attributes dropped by governance (a leaked credential + a high-cardinality id per trace)</div></div>
        <div className="card"><div className="big">{snap.otel.results.gate}</div>
          <div className="label">Frozen eval gate</div></div>
      </div>

      <h3>SLOs over the full 100-trace window (computed before sampling)</h3>
      <table>
        <thead><tr><th>SLO</th><th>Target</th><th>Attainment</th><th>Bad events</th><th>Error budget</th></tr></thead>
        <tbody>
          {snap.otel.slos.map((s: any) => (
            <tr key={s.name}>
              <td>{s.name}</td><td>{pct(s.target)}</td>
              <td className={s.budget_exhausted ? "fail" : "pass"}>{pct(s.attainment)}</td>
              <td>{s.bad} of {s.total}</td>
              <td>{s.budget_consumed} consumed of {s.budget_total} allowed - {s.budget_exhausted ? "exhausted (this window contains 12 designed incidents)" : "within budget"}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Incident-replay cases (diagnosed from span data alone)</h3>
      <table>
        <thead><tr><th>Case</th><th>Expected layer</th><th>Diagnosed layer</th><th>Evidence span</th><th>Why</th></tr></thead>
        <tbody>
          {snap.otel.cases.map((c: any) => (
            <tr key={c.case_id}>
              <td className="mono">{c.case_id}</td><td>{c.expected_layer}</td>
              <td className={c.passed ? "pass" : "fail"}>{c.layer}</td>
              <td className="mono">{c.evidence_span}</td><td>{c.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h3>Wide events (one flattened row per root span, sample)</h3>
      <table>
        <thead><tr><th>Trace</th><th>Case</th><th>Route</th><th>Status</th><th>Duration (ms)</th><th>Spans</th><th>Error spans</th><th>Services</th></tr></thead>
        <tbody>
          {snap.otel.wide_events_sample.map((e: any) => (
            <tr key={e.trace_id}>
              <td className="mono">{e.trace_id.slice(0, 8)}</td>
              <td className="mono">{e.case_id ?? "-"}</td>
              <td className="mono">{e.route}</td>
              <td className={e.status === "ERROR" ? "fail" : "pass"}>{e.status_code}</td>
              <td>{e.duration_ms}</td><td>{e.span_count}</td><td>{e.error_span_count}</td>
              <td className="mono">{e.services.join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
