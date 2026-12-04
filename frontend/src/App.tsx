import { useEffect, useState } from "react";
import bundledSnapshot from "./snapshot.json";

type Snap = typeof bundledSnapshot;
const API = "http://localhost:8000";

async function loadFromApi(): Promise<Snap | null> {
  try {
    const [summary, traces, replay, integration, bookings] = await Promise.all(
      ["/api/summary", "/api/traces", "/api/replay", "/api/integration", "/api/bookings"]
        .map(async (p) => {
          const r = await fetch(`${API}${p}`, { signal: AbortSignal.timeout(1500) });
          if (!r.ok) throw new Error(p);
          return r.json();
        })
    );
    return {
      results: summary.results,
      traces, replay, integration, bookings,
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
    </div>
  );
}
