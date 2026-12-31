"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { SeverityBadge } from "@/components/ui";
import { fmtDate } from "@/lib/trust";

export type InvestigationRow = {
  id: string;
  title: string;
  description: string;
  severity: string;
  status: string;
  root_component_id: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  notes_count: number | null;
};

const STATUS_STYLES: Record<string, string> = {
  open: "text-untrust border-untrust/40",
  active: "text-degraded border-degraded/40",
  contained: "text-quarantined border-quarantined/40",
  resolved: "text-trust border-trust/40",
};

export default function InvestigationsClient({ initial }: { initial: InvestigationRow[] }) {
  const router = useRouter();
  const [rows, setRows] = useState(initial);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [severity, setSeverity] = useState("medium");
  const [rootComponent, setRootComponent] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch("/api/backend/investigations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title, description, severity,
          root_component_id: rootComponent.trim() || null,
        }),
      });
      const body = await res.json();
      if (!res.ok) {
        setError(typeof body.detail === "string" ? body.detail : "creation failed (operator role required)");
        return;
      }
      setRows((rs) => [{ ...body, notes_count: 0 }, ...rs]);
      setTitle(""); setDescription(""); setRootComponent("");
      router.push(`/app/investigations/${body.id}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <form onSubmit={create} className="space-y-2 rounded-[10px] border border-hairline bg-surface p-4">
        <div className="microlabel">New investigation</div>
        <input required value={title} onChange={(e) => setTitle(e.target.value)}
          placeholder="title (e.g. Suspected MCP server compromise)"
          className="w-full rounded-lg border border-hairline bg-canvas px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
        <textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={2}
          placeholder="description / initial hypothesis"
          className="w-full rounded-lg border border-hairline bg-canvas px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
        <div className="flex flex-wrap gap-2">
          <select value={severity} onChange={(e) => setSeverity(e.target.value)} aria-label="Severity"
            className="rounded-lg border border-hairline bg-canvas px-2.5 py-2 text-sm">
            <option value="low">low</option>
            <option value="medium">medium</option>
            <option value="high">high</option>
            <option value="critical">critical</option>
          </select>
          <input value={rootComponent} onChange={(e) => setRootComponent(e.target.value)}
            placeholder="root component id (optional uuid)"
            className="min-w-52 flex-1 rounded-lg border border-hairline bg-canvas px-3 py-2 text-xs outline-none placeholder:text-ink-faint focus:border-accent/60" />
          <button type="submit" disabled={busy}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-canvas disabled:opacity-50">
            {busy ? "…" : "Open case"}
          </button>
        </div>
        {error ? <p role="alert" className="text-xs text-untrust">{error}</p> : null}
      </form>

      {rows.length === 0 ? (
        <p className="rounded-[10px] border border-dashed border-hairline px-4 py-8 text-center text-sm text-ink-faint">
          No investigations yet. Open a case from a compromised component to pull in blast radius, detections and notes.
        </p>
      ) : (
        <ul className="space-y-2">
          {rows.map((i) => (
            <li key={i.id}>
              <a href={`/app/investigations/${i.id}`}
                className="flex flex-wrap items-center gap-2 rounded-[10px] border border-hairline bg-surface px-3 py-2.5 hover:border-accent/40">
                <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${STATUS_STYLES[i.status] ?? ""}`}>
                  {i.status}
                </span>
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{i.title}</span>
                <SeverityBadge severity={i.severity} />
                <span className="text-[10px] text-ink-faint">{i.notes_count ?? 0} notes</span>
                <span className="text-[10px] text-ink-faint">{fmtDate(i.created_at)}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
