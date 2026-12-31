import { apiFetch } from "@/lib/api";
import { Card, EmptyState } from "@/components/ui";
import PolicyCentreClient, { type PolicyRevision, type PolicyRow } from "@/components/PolicyCentreClient";

type ApiPolicy = {
  id: string; name: string; rules: Record<string, unknown>;
  effective_rules: Record<string, unknown>; is_default: boolean;
};

export default async function PolicyCentrePage() {
  let policies: PolicyRow[];
  try {
    const raw = await apiFetch<ApiPolicy[]>("/api/v1/policies");
    const revisions = await Promise.all(
      raw.map((p) =>
        apiFetch<PolicyRevision[]>(`/api/v1/policies/${p.id}/revisions`).catch(() => [] as PolicyRevision[]),
      ),
    );
    policies = raw.map((p, i) => ({ ...p, revisions: revisions[i] }));
  } catch (e) {
    return <EmptyState title="Could not load policies" hint={(e as { message?: string }).message} />;
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Policy Centre</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Expected-execution enforcement: deviation severity → trust state, quarantine and
          certification switches, detection enforcement, propagation scope — with revision history and dry-run simulation.
        </p>
      </header>
      <Card title="Tenant trust policy">
        <PolicyCentreClient policies={policies} />
      </Card>
    </div>
  );
}
