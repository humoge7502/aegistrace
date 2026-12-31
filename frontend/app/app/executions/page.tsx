import Link from "next/link";

import { apiFetch } from "@/lib/api";
import { Card, EmptyState, TrustBadge } from "@/components/ui";
import { fmtDate } from "@/lib/trust";

type ExecutionRow = {
  id: string;
  external_id: string;
  agent_ref: string;
  agent_version: string | null;
  environment: string | null;
  project: string | null;
  status: string;
  trust_state: string;
  started_at: string;
  finished_at: string | null;
};

type Filters = {
  agent_ref?: string;
  trust_state?: string;
  status?: string;
  environment?: string;
  project?: string;
};

const TRUST_STATES = ["TRUSTED", "RE-CERTIFIED", "DEGRADED", "UNKNOWN", "QUARANTINED", "UNTRUSTED", "COMPROMISED"];
const STATUSES = ["running", "completed", "failed"];

export default async function ExecutionsPage({
  searchParams,
}: {
  searchParams: Promise<Filters>;
}) {
  const f = await searchParams;
  const params = new URLSearchParams();
  for (const key of ["agent_ref", "trust_state", "status", "environment", "project"] as const) {
    const value = f[key]?.trim();
    if (value) params.set(key, value);
  }
  const qs = params.toString();
  const hasFilters = qs.length > 0;

  let rows: ExecutionRow[];
  try {
    rows = await apiFetch<ExecutionRow[]>(`/api/v1/executions${qs ? `?${qs}` : ""}`);
  } catch (e) {
    return <EmptyState title="Could not load executions" hint={(e as { message?: string }).message} />;
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Executions</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Every attested agent run. Click one for its AI Execution Passport and causal graph.
        </p>
      </header>

      <form method="GET" action="/app/executions" className="rounded-[10px] border border-hairline bg-surface p-4">
        <div className="microlabel mb-2">Search &amp; filter</div>
        <div className="flex flex-wrap items-end gap-2 text-xs">
          <label className="flex flex-col gap-1 text-ink-dim">
            agent_ref
            <input name="agent_ref" defaultValue={f.agent_ref ?? ""} placeholder="support-agent"
              className="w-40 rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs outline-none placeholder:text-ink-faint focus:border-accent/60" />
          </label>
          <label className="flex flex-col gap-1 text-ink-dim">
            trust state
            <select name="trust_state" defaultValue={f.trust_state ?? ""}
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs">
              <option value="">all</option>
              {TRUST_STATES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-ink-dim">
            status
            <select name="status" defaultValue={f.status ?? ""}
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs">
              <option value="">all</option>
              {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-ink-dim">
            environment
            <input name="environment" defaultValue={f.environment ?? ""} placeholder="production"
              className="w-32 rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs outline-none placeholder:text-ink-faint focus:border-accent/60" />
          </label>
          <label className="flex flex-col gap-1 text-ink-dim">
            project
            <input name="project" defaultValue={f.project ?? ""} placeholder="support-assistant"
              className="w-36 rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs outline-none placeholder:text-ink-faint focus:border-accent/60" />
          </label>
          <button type="submit"
            className="rounded-lg bg-accent px-3.5 py-1.5 text-xs font-semibold text-canvas">
            Apply filters
          </button>
          {hasFilters ? (
            <Link href="/app/executions" className="px-1 py-1.5 text-[11px] text-ink-faint hover:text-ink">
              clear
            </Link>
          ) : null}
          <span className="ml-auto mono text-[11px] text-ink-faint">{rows.length} shown</span>
        </div>
        {hasFilters ? (
          <p className="mono mt-2 text-[10px] text-ink-faint">
            filters: {Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${v}`).join(" · ")}
          </p>
        ) : null}
      </form>

      {rows.length === 0 ? (
        <EmptyState
          title={hasFilters ? "No executions match these filters" : "No executions recorded"}
          hint={hasFilters
            ? "Clear the filters or widen the search."
            : "Run `python demo/killer_demo.py` with the backend up, or instrument your agent with the SDK."}
        />
      ) : (
        <Card>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-hairline text-left">
                  <th className="microlabel px-3 py-2">Run</th>
                  <th className="microlabel px-3 py-2">Agent</th>
                  <th className="microlabel px-3 py-2">Environment</th>
                  <th className="microlabel px-3 py-2">Status</th>
                  <th className="microlabel px-3 py-2">Trust state</th>
                  <th className="microlabel px-3 py-2">Started</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className="border-b border-hairline/50 transition-colors last:border-0 hover:bg-surface-2">
                    <td className="px-3 py-2.5">
                      <Link className="mono text-accent hover:underline" href={`/app/executions/${r.id}`}>
                        {r.external_id}
                      </Link>
                    </td>
                    <td className="px-3 py-2.5 text-ink-dim">
                      {r.agent_ref}
                      {r.agent_version ? <span className="mono text-ink-faint"> @{r.agent_version}</span> : null}
                    </td>
                    <td className="mono px-3 py-2.5 text-[11px] text-ink-faint">
                      {r.environment ?? "—"}{r.project ? ` · ${r.project}` : ""}
                    </td>
                    <td className="px-3 py-2.5 text-ink-dim">{r.status}</td>
                    <td className="px-3 py-2.5"><TrustBadge state={r.trust_state} small /></td>
                    <td className="px-3 py-2.5 text-xs text-ink-faint">{fmtDate(r.started_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
