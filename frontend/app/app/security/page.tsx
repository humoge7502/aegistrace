import { apiFetch } from "@/lib/api";
import { Card, EmptyState, StatTile } from "@/components/ui";
import DetectionsClient, { type Detection } from "@/components/DetectionsClient";

type Summary = {
  total: number;
  open: number;
  by_severity: Record<string, number>;
  by_status: Record<string, number>;
  by_category: Record<string, number>;
  open_incidents: number;
};

export default async function SecurityCentrePage() {
  let summary: Summary;
  let detections: Detection[];
  try {
    [summary, detections] = await Promise.all([
      apiFetch<Summary>("/api/v1/security/summary"),
      apiFetch<Detection[]>("/api/v1/detections?limit=100"),
    ]);
  } catch (e) {
    return <EmptyState title="Could not load Security Centre" hint={(e as { message?: string }).message} />;
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Security Centre</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Runtime threat-detection findings with explicit confidence and basis
          (observed fact vs inferred heuristic). Alert-only unless the tenant policy enforces detections.
        </p>
      </header>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatTile label="Detections" value={summary.total} />
        <StatTile label="Open" value={summary.open} state="UNTRUSTED" />
        <StatTile label="Critical" value={summary.by_severity.critical ?? 0} state="QUARANTINED" />
        <StatTile label="Open incidents" value={summary.open_incidents} state="COMPROMISED" />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="By category">
          {Object.keys(summary.by_category).length === 0 ? (
            <p className="text-sm text-ink-faint">No detections recorded yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {Object.entries(summary.by_category).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
                <li key={k} className="flex items-center justify-between rounded border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs">
                  <span className="mono text-ink-dim">{k}</span>
                  <span className="mono">{v}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="By status">
          {Object.keys(summary.by_status).length === 0 ? (
            <p className="text-sm text-ink-faint">Nothing triaged yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {Object.entries(summary.by_status).map(([k, v]) => (
                <li key={k} className="flex items-center justify-between rounded border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs">
                  <span className="mono text-ink-dim">{k}</span>
                  <span className="mono">{v}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card title="Detections">
        <DetectionsClient initial={detections} />
      </Card>
    </div>
  );
}
