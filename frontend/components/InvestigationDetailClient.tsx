"use client";

import Link from "next/link";
import { useState } from "react";

import { JsonEvidence, SeverityBadge } from "@/components/ui";
import { fmtDate } from "@/lib/trust";

export type InvestigationNote = { id: string; author: string; body: string; created_at: string };
export type TimelineItem = { type: string; ts: string | null; summary: string; ref?: string };

export type BlastRadius = {
  component: { id: string; name: string; kind: string; trust_state: string };
  confirmed_executions: number;
  possible_executions: number;
  outputs: { external_id: string; trust_state: string; quarantined: boolean; exposure: string }[];
  certificates: { serial: string; status: string }[];
  dependent_components: { name: string; confidence: number }[];
  remediation: string[];
  exposure_window: { first_exposure: string | null; last_exposure: string | null };
  report: string;
};

export type Report = {
  generated_at: string;
  summary: Record<string, number | null>;
  blast_radius: BlastRadius | null;
  remediation: string[];
  limitations: string[];
  timeline: TimelineItem[];
};

export type AiSummary = {
  ai_generated: boolean;
  model: string;
  generated_at: string;
  summary: string;
  evidence_refs: Record<string, unknown>;
  disclaimer: string;
  stale?: boolean;
  truncated?: boolean;
  contract?: { required_sections: string[]; present_sections?: string[]; missing_sections: string[] };
};

export type InvestigationDetail = {
  id: string; title: string; description: string; severity: string; status: string;
  root_component_id: string | null; created_by: string; created_at: string;
  updated_at: string; resolved_at: string | null; notes: InvestigationNote[];
  report: Report | Record<string, never>;
  ai_summary?: AiSummary | null;
};

function hasReport(r: Report | Record<string, never>): r is Report {
  return typeof r === "object" && r !== null && "summary" in r;
}

// Layer-12 guard: a stored AI summary is only valid for the exact report snapshot
// it was generated from. If the deterministic report was regenerated afterwards
// (or notes were added since), surface the summary as stale rather than live.
function aiSummaryStale(ai: AiSummary, report: Report | Record<string, never>): boolean {
  const refs = ai.evidence_refs as { report_generated_at?: string; notes_excluded?: number } | undefined;
  if (!hasReport(report)) return false;
  if (refs?.report_generated_at && refs.report_generated_at !== report.generated_at) return true;
  const noteCount = (report.timeline ?? []).filter((e) => e.type === "note").length;
  if (typeof refs?.notes_excluded === "number" && refs.notes_excluded !== noteCount) return true;
  return false;
}

const TYPE_COLOR: Record<string, string> = {
  note: "text-accent", detection: "text-untrust", exposure: "text-degraded",
  output: "text-quarantined", certificate: "text-unknown", incident: "text-compromised",
};

export default function InvestigationDetailClient({ initial, timeline: initialTimeline }: {
  initial: InvestigationDetail; timeline: TimelineItem[];
}) {
  const [inv, setInv] = useState(initial);
  const [notes, setNotes] = useState<InvestigationNote[]>(initial.notes);
  const [report, setReport] = useState<Report | Record<string, never>>(initial.report);
  const [aiSummary, setAiSummary] = useState<AiSummary | null>(initial.ai_summary ?? null);
  const [aiError, setAiError] = useState<string | null>(null);
  const [timeline, setTimeline] = useState<TimelineItem[]>(initialTimeline);
  const [noteBody, setNoteBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function refreshTimeline() {
    const res = await fetch(`/api/backend/investigations/${inv.id}/timeline`);
    if (res.ok) {
      const body = await res.json();
      setTimeline(body.timeline ?? []);
    }
  }

  async function setStatus(status: string) {
    setBusy(true); setError(null);
    try {
      const res = await fetch(`/api/backend/investigations/${inv.id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "update failed"); return; }
      setInv((x) => ({ ...x, ...body, notes: x.notes }));
      await refreshTimeline();
    } finally { setBusy(false); }
  }

  async function addNote(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const res = await fetch(`/api/backend/investigations/${inv.id}/notes`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ body: noteBody }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "note failed"); return; }
      setNotes((ns) => [...ns, body]);
      setNoteBody("");
      setAiSummary((s) => (s ? { ...s, stale: true } : s));
      await refreshTimeline();
    } finally { setBusy(false); }
  }

  async function generateReport() {
    setBusy(true); setError(null);
    try {
      const res = await fetch(`/api/backend/investigations/${inv.id}/report`, { method: "POST" });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "report failed"); return; }
      setReport(body);
      setTimeline(body.timeline ?? []);
    } finally { setBusy(false); }
  }

  async function generateAiSummary() {
    setBusy(true); setAiError(null);
    try {
      const res = await fetch(`/api/backend/investigations/${inv.id}/ai-summary`, { method: "POST" });
      const body = await res.json();
      if (!res.ok) {
        setAiError(typeof body.detail === "string" ? body.detail : "AI summary failed");
        return;
      }
      setAiSummary(body);
    } finally { setBusy(false); }
  }

  const blast = hasReport(report) ? report.blast_radius : null;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={inv.severity} />
        <span className="microlabel">status</span>
        <select value={inv.status} disabled={busy} onChange={(e) => setStatus(e.target.value)}
          className="rounded border border-hairline bg-surface px-2 py-1 text-xs">
          <option value="open">open</option>
          <option value="active">active</option>
          <option value="contained">contained</option>
          <option value="resolved">resolved</option>
        </select>
        {inv.root_component_id ? (
          <Link href={`/app/components`} className="text-xs text-accent hover:underline">
            root component ↗
          </Link>
        ) : null}
        <span className="ml-auto text-[10px] text-ink-faint">
          created by {inv.created_by} · {fmtDate(inv.created_at)}
        </span>
      </div>
      {inv.description ? <p className="text-sm text-ink-dim">{inv.description}</p> : null}
      {error ? <p role="alert" className="text-xs text-untrust">{error}</p> : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-[10px] border border-hairline bg-surface">
          <header className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
            <h2 className="microlabel">Notes ({notes.length})</h2>
          </header>
          <div className="space-y-2 p-4">
            {notes.length === 0 ? <p className="text-xs text-ink-faint">No notes yet.</p> : (
              <ul className="space-y-2">
                {notes.map((n) => (
                  <li key={n.id} className="rounded-lg border border-hairline bg-surface-2 px-3 py-2">
                    <div className="text-xs text-ink">{n.body}</div>
                    <div className="mt-1 text-[10px] text-ink-faint">{n.author} · {fmtDate(n.created_at)}</div>
                  </li>
                ))}
              </ul>
            )}
            <form onSubmit={addNote} className="flex gap-2">
              <input required value={noteBody} onChange={(e) => setNoteBody(e.target.value)}
                placeholder="add a note…"
                className="min-w-0 flex-1 rounded-lg border border-hairline bg-canvas px-3 py-1.5 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
              <button disabled={busy} type="submit"
                className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-canvas disabled:opacity-50">
                Add
              </button>
            </form>
          </div>
        </section>

        <section className="rounded-[10px] border border-hairline bg-surface">
          <header className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
            <h2 className="microlabel">Timeline</h2>
          </header>
          <div className="max-h-96 space-y-1.5 overflow-auto p-4">
            {timeline.length === 0 ? <p className="text-xs text-ink-faint">No timeline events.</p> : (
              <ul className="space-y-1.5">
                {timeline.map((e, idx) => (
                  <li key={idx} className="rounded border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs">
                    <span className={`mono mr-1.5 text-[10px] uppercase ${TYPE_COLOR[e.type] ?? "text-ink-faint"}`}>{e.type}</span>
                    <span className="text-ink-dim">{e.summary}</span>
                    <span className="ml-1 text-[10px] text-ink-faint">{fmtDate(e.ts)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
          <h2 className="microlabel">Investigation report</h2>
          <button disabled={busy} onClick={generateReport}
            className="rounded border border-accent/40 bg-accent/10 px-2.5 py-1 text-[10px] font-semibold text-accent disabled:opacity-40">
            {hasReport(report) ? "regenerate" : "generate report"}
          </button>
        </header>
        <div className="space-y-3 p-4">
          {!hasReport(report) ? (
            <p className="text-xs text-ink-faint">
              No report yet. Generating builds a deterministic report from stored evidence only.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap gap-2 text-[10px]">
                {Object.entries(report.summary).map(([k, v]) => (
                  <span key={k} className="rounded border border-hairline bg-surface-2 px-2 py-1">
                    <span className="text-ink-faint">{k}: </span>
                    <span className="mono">{v ?? "—"}</span>
                  </span>
                ))}
              </div>
              {blast ? (
                <>
                  <p className="text-sm text-ink-dim">{blast.report}</p>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-hairline text-left text-ink-faint">
                          <th className="py-1.5 pr-3 font-medium">Output</th>
                          <th className="py-1.5 pr-3 font-medium">Exposure</th>
                          <th className="py-1.5 pr-3 font-medium">Trust</th>
                          <th className="py-1.5 font-medium">Quarantined</th>
                        </tr>
                      </thead>
                      <tbody>
                        {blast.outputs.slice(0, 20).map((o) => (
                          <tr key={o.external_id} className="border-b border-hairline/50 last:border-0">
                            <td className="mono py-1.5 pr-3 text-accent">{o.external_id}</td>
                            <td className="py-1.5 pr-3">{o.exposure}</td>
                            <td className="py-1.5 pr-3">{o.trust_state}</td>
                            <td className="py-1.5">{o.quarantined ? "yes" : "no"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              ) : null}
              <div>
                <div className="microlabel mb-1">Remediation</div>
                <ul className="list-inside list-disc space-y-1 text-xs text-ink-dim">
                  {report.remediation.map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              </div>
              <details>
                <summary className="cursor-pointer text-xs text-ink-faint">Limitations & raw report</summary>
                <div className="mt-2 space-y-2">
                  <ul className="list-inside list-disc space-y-1 text-xs text-ink-faint">
                    {report.limitations.map((l, i) => <li key={i}>{l}</li>)}
                  </ul>
                  <JsonEvidence data={report} />
                </div>
              </details>
            </>
          )}
        </div>
      </section>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
          <h2 className="microlabel">AI-assisted summary (interpretation, not evidence)</h2>
          <button disabled={busy} onClick={generateAiSummary}
            className="rounded border border-accent/40 bg-accent/10 px-2.5 py-1 text-[10px] font-semibold text-accent disabled:opacity-40">
            {aiSummary ? "regenerate" : "generate AI summary"}
          </button>
        </header>
        <div className="space-y-3 p-4">
          {aiError ? <p role="alert" className="text-xs text-untrust">{aiError}</p> : null}
          {!aiSummary ? (
            <p className="text-xs text-ink-faint">
              Optional: summarises the deterministic report above using a configured OpenAI-compatible
              model. Disabled unless an operator configures <span className="mono">AEGISTRACE_AI_SUMMARY_ENDPOINT</span>{" "}
              and <span className="mono">AEGISTRACE_AI_SUMMARY_API_KEY</span>. Only this tenant&apos;s report
              view is sent to the model; the result is labelled AI-generated and stored alongside the report.
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2 text-[10px]">
                <span className="rounded border border-degraded/40 bg-degraded/10 px-1.5 py-0.5 font-semibold text-degraded">
                  AI-generated
                </span>
                <span className="mono text-ink-faint">model {aiSummary.model}</span>
                <span className="text-ink-faint">{fmtDate(aiSummary.generated_at)}</span>
                {aiSummary.stale === true || aiSummaryStale(aiSummary, report) ? (
                  <span className="rounded border border-untrust/40 bg-untrust/10 px-1.5 py-0.5 font-semibold text-untrust">
                    stale — report/notes changed after this summary; regenerate
                  </span>
                ) : null}
                {aiSummary.truncated ? (
                  <span className="rounded border border-degraded/40 bg-degraded/10 px-1.5 py-0.5 font-semibold text-degraded">
                    truncated
                  </span>
                ) : null}
              </div>
              <pre className="mono whitespace-pre-wrap rounded-lg border border-hairline bg-canvas p-3 text-[11px] leading-relaxed text-ink-dim">
                {aiSummary.summary}
              </pre>
              <p className="text-[10px] text-ink-faint">{aiSummary.disclaimer}</p>
              {aiSummary.contract && (aiSummary.contract.missing_sections ?? []).length > 0 ? (
                <p className="text-[10px] text-degraded">
                  Output does not contain the requested sections: {aiSummary.contract.missing_sections.join(", ")}
                </p>
              ) : null}
            </>
          )}
        </div>
      </section>
    </div>
  );
}
