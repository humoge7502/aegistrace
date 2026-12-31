import { apiFetch } from "@/lib/api";
import { EmptyState } from "@/components/ui";
import InvestigationsClient, { type InvestigationRow } from "@/components/InvestigationsClient";

export default async function InvestigationsPage() {
  let rows: InvestigationRow[];
  try {
    rows = await apiFetch<InvestigationRow[]>("/api/v1/investigations");
  } catch (e) {
    return <EmptyState title="Could not load investigations" hint={(e as { message?: string }).message} />;
  }
  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Investigations</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Evidence-grounded cases: blast radius, detection timeline, notes and generated reports
          (deterministic from stored telemetry — nothing is invented).
        </p>
      </header>
      <InvestigationsClient initial={rows} />
    </div>
  );
}
