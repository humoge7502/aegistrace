import Link from "next/link";

import { apiFetch, apiFetchText, type ApiError } from "@/lib/api";
import { Card, StatTile, TrustBadge } from "@/components/ui";

type ComplianceReport = {
  report_type: string;
  generated_at: string;
  period: { days: number; from: string; to: string };
  tenant: { id: string; name: string; plan: string };
  usage_totals: Record<string, number>;
  executions: { total: number; by_trust_state: Record<string, number> };
  detections: {
    total: number; by_severity: Record<string, number>;
    by_status: Record<string, number>; false_positives: number;
  };
  incidents: { total: number; open: number; by_status: Record<string, number> };
  investigations_open: number;
  certificates: { total: number; by_status: Record<string, number>; issued_in_window: number };
  signing_keys: { active: number; retired: number; revoked: number };
  chain_verification: {
    valid: boolean;
    raw_events: { valid: boolean; checked: number; head_seq: number; floor_seq: number };
    audit_log: { valid: boolean; checked: number };
  };
  capabilities: { content_capture: string; retention_days: number; offline_verification: string };
  limitations: string[];
  disclaimer: string;
};

type Inventory = {
  count: number;
  components: {
    id: string; kind: string; name: string; version: string | null;
    digest_observed: string | null; trust_state: string;
  }[];
};

type Projects = {
  count: number;
  projects: {
    project: string | null; environment: string | null; executions: number;
    by_trust_state: Record<string, number>; last_seen: string | null;
  }[];
};

export default async function ReportsPage() {
  let report: ComplianceReport | null = null;
  let reportError: ApiError | null = null;
  let markdown: string | null = null;
  let inventory: Inventory | null = null;

  try {
    report = await apiFetch<ComplianceReport>("/api/v1/reports/compliance?days=30");
  } catch (e) {
    reportError = e as ApiError;
  }
  if (report) {
    try {
      markdown = await apiFetchText("/api/v1/reports/compliance?days=30&format=markdown");
    } catch {
      markdown = null;
    }
  }
  try {
    inventory = await apiFetch<Inventory>("/api/v1/inventory");
  } catch {
    inventory = null;
  }
  let projects: Projects | null = null;
  try {
    projects = await apiFetch<Projects>("/api/v1/projects");
  } catch {
    projects = null;
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Reports &amp; inventory</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Self-attested compliance summary over stored telemetry, the AI-component inventory and a
          CycloneDX 1.5 export. Reports are operational summaries, not certifications.
        </p>
      </header>

      {report ? (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatTile label="Executions (30d)" value={report.executions.total} />
            <StatTile label="Detections (30d)" value={report.detections.total} state="UNTRUSTED" />
            <StatTile label="Open incidents" value={report.incidents.open} state="COMPROMISED" />
            <StatTile label="Certificates" value={report.certificates.total} state="TRUSTED" />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Integrity verification (at generation)">
              <ul className="space-y-1.5 text-xs text-ink-dim">
                <li>
                  Raw-event hash chain:{" "}
                  <span className={report.chain_verification.raw_events.valid ? "text-trust" : "text-untrust"}>
                    {report.chain_verification.raw_events.valid ? "valid" : "INVALID"}
                  </span>{" "}
                  <span className="mono text-ink-faint">
                    ({report.chain_verification.raw_events.checked} rows, head seq{" "}
                    {report.chain_verification.raw_events.head_seq})
                  </span>
                </li>
                <li>
                  Audit hash chain:{" "}
                  <span className={report.chain_verification.audit_log.valid ? "text-trust" : "text-untrust"}>
                    {report.chain_verification.audit_log.valid ? "valid" : "INVALID"}
                  </span>{" "}
                  <span className="mono text-ink-faint">
                    ({report.chain_verification.audit_log.checked} rows)
                  </span>
                </li>
                <li>
                  Signing keys: active {report.signing_keys.active} · retired {report.signing_keys.retired} ·
                  revoked {report.signing_keys.revoked}
                </li>
                <li>Detections marked false positive: {report.detections.false_positives}</li>
                <li>Open investigations: {report.investigations_open}</li>
                <li>Content capture: {report.capabilities.content_capture}</li>
                <li>Retention: {report.capabilities.retention_days} days</li>
              </ul>
              <p className="mt-3 text-[11px] text-ink-faint">{report.disclaimer}</p>
            </Card>

            <Card title="Trust state distribution (30d)">
              {Object.keys(report.executions.by_trust_state).length === 0 ? (
                <p className="text-sm text-ink-faint">No executions in the period.</p>
              ) : (
                <ul className="space-y-1.5">
                  {Object.entries(report.executions.by_trust_state)
                    .sort((a, b) => b[1] - a[1])
                    .map(([state, n]) => (
                      <li key={state} className="flex items-center justify-between rounded border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs">
                        <TrustBadge state={state} small />
                        <span className="mono tnum">{n}</span>
                      </li>
                    ))}
                </ul>
              )}
            </Card>
          </div>

          {markdown ? (
            <Card
              title="Markdown report"
              action={
                <a href="/api/backend/reports/compliance?days=30&format=markdown" target="_blank"
                   rel="noreferrer" className="text-xs text-accent hover:underline">
                  open raw markdown ↗
                </a>
              }
            >
              <details>
                <summary className="cursor-pointer text-xs text-ink-dim">show report</summary>
                <pre className="mono mt-2 max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border border-hairline bg-canvas p-3 text-[11px] leading-relaxed text-ink-dim">
                  {markdown}
                </pre>
              </details>
            </Card>
          ) : null}
        </>
      ) : (
        <Card title="Compliance report">
          {reportError && reportError.status === 402 ? (
            <div className="space-y-2">
              <p className="text-sm text-ink-dim">
                Compliance reports are a Professional / Enterprise feature. The core product — provenance,
                verification, detections, certificates and evidence export — stays available on Community.
              </p>
              <p className="text-xs text-ink-faint">
                An admin can switch plans from <Link href="/app/admin" className="text-accent hover:underline">Administration</Link>{" "}
                (billing-ready; no payment processing is active).
              </p>
              <p className="mono text-[11px] text-ink-faint">{reportError.message}</p>
            </div>
          ) : (
            <p className="text-sm text-ink-dim">{reportError?.message ?? "Report unavailable."}</p>
          )}
        </Card>
      )}

      {projects && projects.projects.length > 0 ? (
        <Card title={`Projects &amp; environments · ${projects.count}`}>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-hairline text-left text-ink-faint">
                  <th className="py-1.5 pr-3 font-medium">Project</th>
                  <th className="py-1.5 pr-3 font-medium">Environment</th>
                  <th className="py-1.5 pr-3 font-medium">Executions</th>
                  <th className="py-1.5 pr-3 font-medium">Trusted</th>
                  <th className="py-1.5 pr-3 font-medium">Not trusted</th>
                  <th className="py-1.5 font-medium">Last seen</th>
                </tr>
              </thead>
              <tbody>
                {projects.projects.map((p, idx) => {
                  const trusted = (p.by_trust_state["TRUSTED"] ?? 0) + (p.by_trust_state["RE-CERTIFIED"] ?? 0);
                  return (
                    <tr key={idx} className="border-b border-hairline/50 last:border-0">
                      <td className="mono py-2 pr-3">{p.project ?? "(unassigned)"}</td>
                      <td className="mono py-2 pr-3 text-ink-dim">{p.environment ?? "(default)"}</td>
                      <td className="py-2 pr-3 tnum">{p.executions}</td>
                      <td className="py-2 pr-3 tnum text-trust">{trusted}</td>
                      <td className="py-2 pr-3 tnum text-degraded">{p.executions - trusted}</td>
                      <td className="py-2 text-ink-faint">{p.last_seen ? p.last_seen.slice(0, 19).replace("T", " ") : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-[11px] text-ink-faint">
            Derived from execution metadata (<span className="mono">project</span>,{" "}
            <span className="mono">environment</span> set by the SDK at{" "}
            <span className="mono">execution.started</span>). Baselines are selected per
            agent + environment.
          </p>
        </Card>
      ) : null}

      <Card
        title={`AI component inventory${inventory ? ` · ${inventory.count}` : ""}`}
        action={
          <a href="/api/backend/inventory/cyclonedx" target="_blank" rel="noreferrer"
             className="text-xs text-accent hover:underline">
            CycloneDX 1.5 (ML-BOM) JSON ↗
          </a>
        }
      >
        {inventory === null ? (
          <p className="text-sm text-ink-faint">Inventory unavailable for this role.</p>
        ) : inventory.components.length === 0 ? (
          <p className="text-sm text-ink-faint">
            No components observed yet. Components are discovered from ingested steps
            (model, tool, mcp_server, package, …).
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-hairline text-left text-ink-faint">
                  <th className="py-1.5 pr-3 font-medium">Kind</th>
                  <th className="py-1.5 pr-3 font-medium">Name</th>
                  <th className="py-1.5 pr-3 font-medium">Version</th>
                  <th className="py-1.5 pr-3 font-medium">Trust</th>
                  <th className="py-1.5 font-medium">Observed digest</th>
                </tr>
              </thead>
              <tbody>
                {inventory.components.slice(0, 60).map((c) => (
                  <tr key={c.id} className="border-b border-hairline/50 last:border-0">
                    <td className="mono py-2 pr-3 text-ink-dim">{c.kind}</td>
                    <td className="mono py-2 pr-3">{c.name}</td>
                    <td className="py-2 pr-3 text-ink-faint">{c.version ?? "—"}</td>
                    <td className="py-2 pr-3"><TrustBadge state={c.trust_state} small /></td>
                    <td className="mono py-2 text-[10px] text-ink-faint">
                      {c.digest_observed ? `${c.digest_observed.slice(0, 22)}…` : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {inventory.components.length > 60 ? (
              <p className="mt-2 text-[11px] text-ink-faint">
                Showing 60 of {inventory.components.length}; download the CycloneDX JSON for the full list.
              </p>
            ) : null}
          </div>
        )}
      </Card>
    </div>
  );
}
