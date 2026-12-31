"use client";

import { useState } from "react";

import { fmtDate } from "@/lib/trust";

export type PolicyRevision = {
  revision: number;
  rules: Record<string, unknown>;
  actor: string;
  created_at: string;
};

export type PolicyRow = {
  id: string;
  name: string;
  rules: Record<string, unknown>;
  effective_rules: Record<string, unknown>;
  is_default: boolean;
  revisions: PolicyRevision[];
};

const STATES = ["UNTRUSTED", "DEGRADED", "UNKNOWN"];
const SEVERITIES = ["critical", "high", "medium", "low"];

function str(v: unknown, fallback: string): string {
  return typeof v === "string" ? v : fallback;
}

function num(v: unknown, fallback: number): number {
  return typeof v === "number" ? v : fallback;
}

function bool(v: unknown, fallback: boolean): boolean {
  return typeof v === "boolean" ? v : fallback;
}

export default function PolicyCentreClient({ policies }: { policies: PolicyRow[] }) {
  const [list, setList] = useState(policies);
  const [selectedId, setSelectedId] = useState(policies[0]?.id ?? "");
  const selected = list.find((p) => p.id === selectedId) ?? list[0];
  const eff = selected?.effective_rules ?? {};

  const [ruleState, setRuleState] = useState<Record<string, string>>({
    critical: str(eff.critical, "UNTRUSTED"),
    high: str(eff.high, "UNTRUSTED"),
    medium: str(eff.medium, "DEGRADED"),
    low: str(eff.low, "DEGRADED"),
    no_baseline: str(eff.no_baseline, "UNKNOWN"),
    compromised_propagation: str(eff.compromised_propagation, "all_history"),
  });
  const [quarantine, setQuarantine] = useState(bool(eff.quarantine_outputs, true));
  const [certify, setCertify] = useState(bool(eff.certify_trusted, true));
  const [enforce, setEnforce] = useState(bool(eff.enforce_detections, false));
  const [minConf, setMinConf] = useState(num(eff.detection_min_confidence, 0.6));
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [simSeverity, setSimSeverity] = useState("high");
  const [simDetection, setSimDetection] = useState("none");
  const [simConf, setSimConf] = useState(0.8);
  const [simResult, setSimResult] = useState<{ resulting_state: string; reason: string; would_certify: boolean; enforced_detections: number } | null>(null);

  function selectPolicy(id: string) {
    const p = list.find((x) => x.id === id);
    if (!p) return;
    setSelectedId(id);
    const e = p.effective_rules;
    setRuleState({
      critical: str(e.critical, "UNTRUSTED"),
      high: str(e.high, "UNTRUSTED"),
      medium: str(e.medium, "DEGRADED"),
      low: str(e.low, "DEGRADED"),
      no_baseline: str(e.no_baseline, "UNKNOWN"),
      compromised_propagation: str(e.compromised_propagation, "all_history"),
    });
    setQuarantine(bool(e.quarantine_outputs, true));
    setCertify(bool(e.certify_trusted, true));
    setEnforce(bool(e.enforce_detections, false));
    setMinConf(num(e.detection_min_confidence, 0.6));
    setMessage(null);
    setSimResult(null);
  }

  async function save() {
    if (!selected) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const rules = {
        critical: ruleState.critical, high: ruleState.high, medium: ruleState.medium, low: ruleState.low,
        no_baseline: ruleState.no_baseline,
        quarantine_outputs: quarantine, certify_trusted: certify,
        compromised_propagation: ruleState.compromised_propagation,
        enforce_detections: enforce, detection_min_confidence: minConf,
      };
      const res = await fetch(`/api/backend/policies/${selected.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(rules),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(typeof body.detail === "string" ? body.detail : "save failed (admin role required)");
        return;
      }
      setList((ls) => ls.map((p) => (p.id === selected.id ? {
        ...p, rules, effective_rules: rules,
        revisions: [{ revision: body.revision, rules, actor: "you", created_at: new Date().toISOString() }, ...p.revisions],
      } : p)));
      setMessage(`Policy saved (revision ${body.revision}).`);
    } finally {
      setBusy(false);
    }
  }

  async function simulate() {
    if (!selected) return;
    setError(null);
    const body: Record<string, unknown> = {
      deviations: simSeverity === "none" ? [] : [{ severity: simSeverity }],
      detections: simDetection === "none" ? [] : [{ severity: simDetection, confidence: simConf }],
      has_baseline: true, has_steps: true,
    };
    const res = await fetch(`/api/backend/policies/${selected.id}/test`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      setError(typeof data.detail === "string" ? data.detail : "simulation failed");
      return;
    }
    setSimResult(data);
  }

  if (!selected) return <p className="text-sm text-ink-faint">No policies.</p>;

  return (
    <div className="space-y-4">
      {list.length > 1 ? (
        <select value={selectedId} onChange={(e) => selectPolicy(e.target.value)}
          className="rounded-lg border border-hairline bg-surface px-2.5 py-1.5 text-xs">
          {list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2">
        {SEVERITIES.map((sev) => (
          <label key={sev} className="flex items-center justify-between gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs">
            <span className="mono text-ink-dim">{sev} deviation →</span>
            <select value={ruleState[sev]} onChange={(e) => setRuleState((r) => ({ ...r, [sev]: e.target.value }))}
              className="rounded border border-hairline bg-canvas px-2 py-1 text-xs">
              {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
        ))}
        <label className="flex items-center justify-between gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs">
          <span className="mono text-ink-dim">no baseline →</span>
          <select value={ruleState.no_baseline} onChange={(e) => setRuleState((r) => ({ ...r, no_baseline: e.target.value }))}
            className="rounded border border-hairline bg-canvas px-2 py-1 text-xs">
            {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label className="flex items-center justify-between gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs">
          <span className="mono text-ink-dim">propagation scope →</span>
          <select value={ruleState.compromised_propagation}
            onChange={(e) => setRuleState((r) => ({ ...r, compromised_propagation: e.target.value }))}
            className="rounded border border-hairline bg-canvas px-2 py-1 text-xs">
            <option value="all_history">all_history</option>
            <option value="from_compromise_time">from_compromise_time</option>
          </select>
        </label>
      </div>

      <div className="flex flex-wrap gap-4 text-xs">
        <label className="flex items-center gap-2"><input type="checkbox" checked={quarantine} onChange={(e) => setQuarantine(e.target.checked)} /> quarantine outputs on UNTRUSTED</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={certify} onChange={(e) => setCertify(e.target.checked)} /> certify trusted executions</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={enforce} onChange={(e) => setEnforce(e.target.checked)} /> enforce detections in trust decision</label>
        <label className="flex items-center gap-2">
          min confidence
          <input type="number" min={0} max={1} step={0.05} value={minConf}
            onChange={(e) => setMinConf(Number(e.target.value))}
            className="w-20 rounded border border-hairline bg-canvas px-2 py-1 text-xs" />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button disabled={busy} onClick={save}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-canvas disabled:opacity-50">
          {busy ? "…" : "Save policy"}
        </button>
        {message ? <span className="text-xs text-trust">{message}</span> : null}
        {error ? <span role="alert" className="text-xs text-untrust">{error}</span> : null}
      </div>

      <div className="rounded-[10px] border border-hairline bg-surface-2 p-3">
        <div className="microlabel mb-2">policy simulator (dry run against the saved policy)</div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <select value={simSeverity} onChange={(e) => setSimSeverity(e.target.value)} aria-label="Simulated deviation severity"
            className="rounded border border-hairline bg-canvas px-2 py-1">
            <option value="none">no deviation</option>
            {SEVERITIES.map((s) => <option key={s} value={s}>{s} deviation</option>)}
          </select>
          <select value={simDetection} onChange={(e) => setSimDetection(e.target.value)} aria-label="Simulated detection severity"
            className="rounded border border-hairline bg-canvas px-2 py-1">
            <option value="none">no detection</option>
            {SEVERITIES.map((s) => <option key={s} value={s}>{s} detection</option>)}
          </select>
          <label className="flex items-center gap-1">confidence
            <input type="number" min={0} max={1} step={0.05} value={simConf}
              onChange={(e) => setSimConf(Number(e.target.value))}
              className="w-16 rounded border border-hairline bg-canvas px-1.5 py-1" />
          </label>
          <button onClick={simulate} className="rounded border border-accent/40 bg-accent/10 px-3 py-1 font-semibold text-accent">
            simulate
          </button>
        </div>
        {simResult ? (
          <p className="mt-2 text-xs text-ink-dim">
            → <span className="mono font-semibold text-ink">{simResult.resulting_state}</span> — {simResult.reason}
            {simResult.would_certify ? " · would certify" : ""}
          </p>
        ) : null}
      </div>

      <div>
        <div className="microlabel mb-2">revision history</div>
        {selected.revisions.length === 0 ? (
          <p className="text-xs text-ink-faint">No recorded revisions yet (first edit creates revision 1).</p>
        ) : (
          <ul className="space-y-1.5">
            {selected.revisions.map((r) => (
              <li key={r.revision} className="flex flex-wrap items-center gap-2 rounded border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs">
                <span className="mono text-accent">r{r.revision}</span>
                <span className="text-ink-faint">by {r.actor}</span>
                <span className="ml-auto text-[10px] text-ink-faint">{fmtDate(r.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
