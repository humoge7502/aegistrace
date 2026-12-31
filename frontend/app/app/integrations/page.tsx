import { apiFetch } from "@/lib/api";
import { Card } from "@/components/ui";
import { INTEGRATIONS } from "@/lib/integrations";
import { fmtDate } from "@/lib/trust";

type ExecutionRow = {
  id: string;
  external_id: string;
  agent_ref: string;
  trust_state: string;
  status: string;
  started_at: string | null;
};

type AgentHealth = {
  agent_ref: string;
  executions: number;
  trusted: number;
  other: number;
  last_seen: string | null;
};

function aggregate(rows: ExecutionRow[]): AgentHealth[] {
  const map = new Map<string, AgentHealth>();
  for (const r of rows) {
    const cur = map.get(r.agent_ref) ?? {
      agent_ref: r.agent_ref, executions: 0, trusted: 0, other: 0, last_seen: null,
    };
    cur.executions += 1;
    if (r.trust_state === "TRUSTED" || r.trust_state === "RE-CERTIFIED") cur.trusted += 1;
    else cur.other += 1;
    if (r.started_at && (!cur.last_seen || r.started_at > cur.last_seen)) cur.last_seen = r.started_at;
    map.set(r.agent_ref, cur);
  }
  return [...map.values()].sort((a, b) => b.executions - a.executions);
}

export default async function IntegrationsPage() {
  let agents: AgentHealth[] = [];
  try {
    const rows = await apiFetch<ExecutionRow[]>("/api/v1/executions?limit=200");
    agents = aggregate(rows);
  } catch {
    agents = [];
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Integrations</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Provider and framework instrumentation lives in the Python SDK — AegisTrace does not hold
          provider credentials or broker model calls. Setup is three lines in your application.
        </p>
      </header>

      <Card title="SDK integration catalog">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-hairline text-left text-ink-faint">
                <th className="py-1.5 pr-3 font-medium">Integration</th>
                <th className="py-1.5 pr-3 font-medium">Module</th>
                <th className="py-1.5 pr-3 font-medium">Records</th>
                <th className="py-1.5 font-medium">Verification</th>
              </tr>
            </thead>
            <tbody>
              {INTEGRATIONS.map((i) => (
                <tr key={i.module} className="border-b border-hairline/50 last:border-0">
                  <td className="py-2 pr-3 font-medium">{i.name}</td>
                  <td className="mono py-2 pr-3 text-accent">{i.module}</td>
                  <td className="py-2 pr-3 text-ink-dim">{i.records}</td>
                  <td className="py-2">
                    <span className={`rounded border px-1.5 py-0.5 text-[10px] ${
                      i.status === "stub-verified"
                        ? "border-trust/40 text-trust"
                        : "border-degraded/40 text-degraded"
                    }`}>
                      {i.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-[11px] text-ink-faint">
          &quot;stub-verified&quot; = exercised by automated tests against fake clients matching the
          provider&apos;s documented call shape. Live-provider calls are <b>unverified</b> in this
          repository (no credentials); verify with your sandbox accounts before relying on them.
        </p>
      </Card>

      <Card title="Observed agent health (last 200 executions)">
        {agents.length === 0 ? (
          <p className="text-sm text-ink-faint">
            No executions recorded yet. Instrument an application with the SDK and events will appear here.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-hairline text-left text-ink-faint">
                  <th className="py-1.5 pr-3 font-medium">Agent</th>
                  <th className="py-1.5 pr-3 font-medium">Executions</th>
                  <th className="py-1.5 pr-3 font-medium">Trusted</th>
                  <th className="py-1.5 pr-3 font-medium">Not trusted</th>
                  <th className="py-1.5 font-medium">Last seen</th>
                </tr>
              </thead>
              <tbody>
                {agents.map((a) => (
                  <tr key={a.agent_ref} className="border-b border-hairline/50 last:border-0">
                    <td className="mono py-2 pr-3">{a.agent_ref}</td>
                    <td className="py-2 pr-3 tnum">{a.executions}</td>
                    <td className="py-2 pr-3 tnum text-trust">{a.trusted}</td>
                    <td className="py-2 pr-3 tnum text-degraded">{a.other}</td>
                    <td className="py-2 text-ink-faint">{fmtDate(a.last_seen)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="mt-2 text-[11px] text-ink-faint">
          Aggregated from the most recent 200 executions visible to this key. &quot;Not trusted&quot;
          includes UNKNOWN (no baseline yet), DEGRADED, UNTRUSTED and QUARANTINED.
        </p>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Instrument in three steps">
          <pre className="mono overflow-auto rounded-lg border border-hairline bg-canvas p-3 text-[11px] leading-relaxed text-ink-dim">{`pip install "aegistrace[openai]"

import aegistrace
from aegistrace.integrations import openai as at_openai

aegistrace.init(endpoint="http://localhost:8420", api_key="at_...",
                agent_ref="support-agent", environment="production")
at_openai.instrument(client)

@aegistrace.trace
def run(q):
    return client.chat.completions.create(model="gpt-4o-mini",
        messages=[{"role": "user", "content": q}])`}</pre>
          <p className="mt-2 text-[11px] text-ink-faint">
            API keys are managed in Administration; create an <span className="mono">agent</span>-role key
            for collectors. See <span className="mono">SDK_GUIDE.md</span> and{" "}
            <span className="mono">INTEGRATIONS.md</span>.
          </p>
        </Card>
        <Card title="What is NOT managed here">
          <ul className="list-inside list-disc space-y-1.5 text-xs text-ink-dim">
            <li>No provider OAuth connections or stored provider credentials.</li>
            <li>No network telemetry collection (eBPF/host agent is roadmap).</li>
            <li>No MCP server registry — MCP servers are attested as components in the graph.</li>
          </ul>
        </Card>
      </div>
    </div>
  );
}
