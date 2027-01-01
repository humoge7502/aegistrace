import { apiFetch } from "@/lib/api";
import { EmptyState } from "@/components/ui";
import GraphExplorerClient from "@/components/GraphExplorerClient";

type ComponentRow = {
  id: string;
  kind: string;
  name: string;
  version: string | null;
  trust_state: string;
};
type ExecutionRow = {
  id: string;
  external_id: string;
  agent_ref: string;
  trust_state: string;
};

export default async function GraphExplorerPage() {
  let components: ComponentRow[];
  let executions: ExecutionRow[];
  try {
    [components, executions] = await Promise.all([
      apiFetch<ComponentRow[]>("/api/v1/components?limit=200"),
      apiFetch<ExecutionRow[]>("/api/v1/executions?limit=100"),
    ]);
  } catch (e) {
    return <EmptyState title="Could not load provenance explorer" hint={(e as { message?: string }).message} />;
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Causal Provenance Explorer</h1>
        <p className="mt-1 max-w-3xl text-sm text-ink-dim">
          Traverse the causal graph forward (what depends on this node) or backward (what
          influenced it). Each hop carries an explicit confidence and basis: observed causal
          edges (1.0) versus declared dependency edges (0.8 per hop).
        </p>
      </header>
      <GraphExplorerClient components={components} executions={executions} />
    </div>
  );
}
