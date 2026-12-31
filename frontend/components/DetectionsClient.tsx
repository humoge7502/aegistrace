"use client";

import Link from "next/link";
import { useState } from "react";

import { SeverityBadge } from "@/components/ui";
import { fmtDate } from "@/lib/trust";

export type Detection = {
  id: string;
  execution_id: string | null;
  rule_id: string;
  rule_version: string;
  category: string;
  title: string;
  description: string;
  severity: string;
  confidence: number;
  basis: string;
  evidence: Record<string, unknown>;
  status: string;
  feedback: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

const STATUS_BADGE: Record<string, string> = {
  open: "text-untrust border-untrust/40",
  acknowledged: "text-degraded border-degraded/40",
  false_positive: "text-unknown border-unknown/40",
  resolved: "text-trust border-trust/40",
};

export default function DetectionsClient({ initial }: { initial: Detection[] }) {
  const [rows, setRows] = useState<Detection[]>(initial);
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  async function reload(nextSeverity: string, nextStatus: string) {
    const params = new URLSearchParams();
    if (nextSeverity) params.set("severity", nextSeverity);
    if (nextStatus) params.set("status", nextStatus);
    const res = await fetch(`/api/backend/detections?${params.toString()}`);
    if (res.ok) setRows(await res.json());
  }

  async function feedback(id: string, nextStatus: string) {
    setBusy(id);
    setError(null);
    try {
      const res = await fetch(`/api/backend/detections/${id}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: nextStatus, note: "" }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(typeof body.detail === "string" ? body.detail : "feedback failed (operator role required)");
        return;
      }
      setRows((rs) => rs.map((r) => (r.id === id ? { ...r, ...body } : r)));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <label className="microlabel" htmlFor="sev-filter">severity</label>
        <select
          id="sev-filter"
          value={severity}
          onChange={(e) => { setSeverity(e.target.value); reload(e.target.value, status); }}
          className="rounded-lg border border-hairline bg-surface px-2.5 py-1.5 text-xs"
        >
          <option value="">all</option>
          <option value="critical">critical</option>
          <option value="high">high</option>
          <option value="medium">medium</option>
          <option value="low">low</option>
        </select>
        <label className="microlabel" htmlFor="status-filter">status</label>
        <select
          id="status-filter"
          value={status}
          onChange={(e) => { setStatus(e.target.value); reload(severity, e.target.value); }}
          className="rounded-lg border border-hairline bg-surface px-2.5 py-1.5 text-xs"
        >
          <option value="">all</option>
          <option value="open">open</option>
          <option value="acknowledged">acknowledged</option>
          <option value="false_positive">false positive</option>
          <option value="resolved">resolved</option>
        </select>
        <span className="ml-auto mono text-xs text-ink-faint">{rows.length} shown</span>
      </div>
      {error ? <p role="alert" className="text-xs text-untrust">{error}</p> : null}
      {rows.length === 0 ? (
        <p className="rounded-[10px] border border-dashed border-hairline px-4 py-8 text-center text-sm text-ink-faint">
          No detections match. The detection engine runs on every finished execution.
        </p>
      ) : (
        <ul className="space-y-2">
          {rows.map((d) => {
            const open = expanded === d.id;
            return (
              <li key={d.id} className="rounded-[10px] border border-hairline bg-surface">
                <div className="flex flex-wrap items-center gap-2 px-3 py-2.5">
                  <SeverityBadge severity={d.severity} />
                  <span className="mono text-[11px] text-accent">{d.rule_id}</span>
                  <span className="microlabel">{d.category}</span>
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">{d.title}</span>
                  <span className="text-[10px] text-ink-faint">{fmtDate(d.created_at)}</span>
                </div>
                <div className="flex flex-wrap items-center gap-2 border-t border-hairline px-3 py-2 text-[11px] text-ink-dim">
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${STATUS_BADGE[d.status] ?? ""}`}>
                    {d.status}
                  </span>
                  <span className="mono">confidence {d.confidence.toFixed(2)}</span>
                  <span className={`rounded border px-1.5 py-0.5 text-[10px] ${d.basis === "observed" ? "border-trust/40 text-trust" : "border-degraded/40 text-degraded"}`}>
                    {d.basis}
                  </span>
                  <span className="mono text-ink-faint">rule v{d.rule_version}</span>
                  {d.execution_id ? (
                    <Link href={`/app/executions/${d.execution_id}`} className="text-accent hover:underline">
                      execution →
                    </Link>
                  ) : null}
                  <span className="ml-auto flex flex-wrap gap-1.5">
                    <button disabled={busy === d.id} onClick={() => feedback(d.id, "acknowledged")}
                      className="rounded border border-hairline px-2 py-0.5 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">
                      acknowledge
                    </button>
                    <button disabled={busy === d.id} onClick={() => feedback(d.id, "false_positive")}
                      className="rounded border border-hairline px-2 py-0.5 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">
                      false positive
                    </button>
                    <button disabled={busy === d.id} onClick={() => feedback(d.id, "resolved")}
                      className="rounded border border-trust/40 bg-trust/10 px-2 py-0.5 text-[10px] text-trust disabled:opacity-40">
                      resolve
                    </button>
                    <button onClick={() => setExpanded(open ? null : d.id)}
                      className="rounded border border-hairline px-2 py-0.5 text-[10px] text-ink-dim hover:text-ink">
                      {open ? "hide evidence" : "evidence"}
                    </button>
                  </span>
                </div>
                {open ? (
                  <div className="space-y-2 border-t border-hairline px-3 py-3">
                    <p className="text-xs text-ink-dim">{d.description}</p>
                    <pre className="mono max-h-64 overflow-auto rounded-lg border border-hairline bg-canvas p-3 text-[11px] leading-relaxed text-ink-dim">
                      {JSON.stringify(d.evidence, null, 2)}
                    </pre>
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
