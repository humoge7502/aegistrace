"use client";

import Link from "next/link";
import { useState } from "react";

import { Card, TrustBadge } from "@/components/ui";

type ComponentRow = {
  id: string; kind: string; name: string; version: string | null; trust_state: string;
};
type ExecutionRow = {
  id: string; external_id: string; agent_ref: string; trust_state: string;
};
type TraverseNode = {
  id: string;
  kind: string;
  node_id: string;
  depth: number;
  confidence: number;
  basis: string;
  via: string | null;
  label?: string;
  trust_state?: string;
  agent_ref?: string;
};
type TraverseEdge = {
  id: string; src: string; dst: string; kind: string; expected: boolean; seq: number | null;
};
type TraverseResult = {
  root: TraverseNode;
  direction: string;
  max_depth: number;
  nodes: TraverseNode[];
  edges: TraverseEdge[];
};

export default function GraphExplorerClient({
  components,
  executions,
}: {
  components: ComponentRow[];
  executions: ExecutionRow[];
}) {
  const [nodeKind, setNodeKind] = useState<"component" | "execution">("component");
  const [nodeId, setNodeId] = useState(components[0]?.id ?? executions[0]?.id ?? "");
  const [direction, setDirection] = useState<"forward" | "backward">("forward");
  const [maxDepth, setMaxDepth] = useState(4);
  const [result, setResult] = useState<TraverseResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const options = nodeKind === "component" ? components : executions;

  function changeKind(next: "component" | "execution") {
    setNodeKind(next);
    const list = next === "component" ? components : executions;
    setNodeId(list[0]?.id ?? "");
    setResult(null);
  }

  async function runTraversal() {
    if (!nodeId) return;
    setBusy(true);
    setError(null);
    try {
      const params = new URLSearchParams({
        node_kind: nodeKind,
        node_id: nodeId,
        direction,
        max_depth: String(maxDepth),
      });
      const res = await fetch(`/api/backend/graph/traverse?${params.toString()}`);
      const body = await res.json();
      if (!res.ok) {
        setError(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
        setResult(null);
        return;
      }
      setResult(body);
    } catch {
      setError("traversal request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <Card title="Start traversal">
        <div className="flex flex-wrap items-end gap-3 text-xs">
          <label className="flex flex-col gap-1 text-ink-dim">
            node kind
            <select
              value={nodeKind}
              onChange={(e) => changeKind(e.target.value as "component" | "execution")}
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs"
            >
              <option value="component">component</option>
              <option value="execution">execution</option>
            </select>
          </label>
          <label className="flex min-w-56 flex-1 flex-col gap-1 text-ink-dim">
            target
            <select
              value={nodeId}
              onChange={(e) => { setNodeId(e.target.value); setResult(null); }}
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs"
            >
              {options.length === 0 ? <option value="">no nodes available</option> : null}
              {options.map((o) => (
                <option key={o.id} value={o.id}>
                  {nodeKind === "component"
                    ? `${(o as ComponentRow).kind} · ${(o as ComponentRow).name}${(o as ComponentRow).version ? `@${(o as ComponentRow).version}` : ""}`
                    : `${(o as ExecutionRow).agent_ref} · ${(o as ExecutionRow).external_id}`}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-ink-dim">
            direction
            <select
              value={direction}
              onChange={(e) => setDirection(e.target.value as "forward" | "backward")}
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs"
            >
              <option value="forward">forward (what depends on this)</option>
              <option value="backward">backward (what influenced this)</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-ink-dim">
            depth
            <input
              type="number"
              min={1}
              max={10}
              value={maxDepth}
              onChange={(e) => setMaxDepth(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
              className="w-20 rounded-lg border border-hairline bg-canvas px-2.5 py-1.5 text-xs"
            />
          </label>
          <button
            type="button"
            disabled={busy || !nodeId}
            onClick={runTraversal}
            className="rounded-lg bg-accent px-3.5 py-1.5 text-xs font-semibold text-canvas disabled:opacity-40"
          >
            {busy ? "traversing…" : "Traverse"}
          </button>
        </div>
        {error ? <p role="alert" className="mt-2 text-xs text-untrust">{error}</p> : null}
      </Card>

      {result ? (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="Nodes" value={result.nodes.length} />
            <Stat label="Edges" value={result.edges.length} />
            <Stat label="Direction" value={result.direction} />
            <Stat label="Max depth" value={result.max_depth} />
          </div>

          <Card title="Reachable nodes">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-hairline text-left">
                    <th className="microlabel px-3 py-2">Label</th>
                    <th className="microlabel px-3 py-2">Kind</th>
                    <th className="microlabel px-3 py-2">Depth</th>
                    <th className="microlabel px-3 py-2">Confidence</th>
                    <th className="microlabel px-3 py-2">Basis</th>
                    <th className="microlabel px-3 py-2">State</th>
                    <th className="microlabel px-3 py-2">Link</th>
                  </tr>
                </thead>
                <tbody>
                  {result.nodes.map((n) => (
                    <tr key={n.id} className="border-b border-hairline/50 last:border-0">
                      <td className="mono px-3 py-2">{n.label ?? n.node_id}</td>
                      <td className="px-3 py-2 text-xs text-ink-dim">{n.kind}</td>
                      <td className="mono px-3 py-2 text-xs">{n.depth}</td>
                      <td className="mono px-3 py-2 text-xs">{n.confidence.toFixed(2)}</td>
                      <td className="px-3 py-2 text-xs text-ink-dim">{n.basis}</td>
                      <td className="px-3 py-2">{n.trust_state ? <TrustBadge state={n.trust_state} small /> : "—"}</td>
                      <td className="px-3 py-2 text-xs">
                        {n.kind === "execution" ? (
                          <Link className="text-accent hover:underline" href={`/app/executions/${n.node_id}`}>open →</Link>
                        ) : (
                          <span className="text-ink-faint">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card title="Edges">
            {result.edges.length === 0 ? (
              <p className="text-sm text-ink-faint">No edges discovered from this node.</p>
            ) : (
              <ul className="space-y-1">
                {result.edges.map((e) => (
                  <li key={e.id} className="flex flex-wrap items-center gap-2 rounded border border-hairline bg-surface-2 px-2.5 py-1.5 font-mono text-[11px]">
                    <span className="text-ink-dim">{e.kind}</span>
                    <span className="truncate">{e.src}</span>
                    <span>→</span>
                    <span className="truncate">{e.dst}</span>
                    {e.seq != null ? <span className="text-ink-faint">seq={e.seq}</span> : null}
                    <span className={e.expected ? "text-trust" : "text-untrust"}>
                      {e.expected ? "expected" : "deviation"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      ) : (
        <p className="rounded-[10px] border border-dashed border-hairline px-4 py-8 text-center text-sm text-ink-faint">
          Choose a component or execution above and run a traversal to inspect its causal neighborhood.
        </p>
      )}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded-[10px] border border-hairline bg-surface px-4 py-3">
      <div className="microlabel">{label}</div>
      <div className="mono mt-1 text-2xl font-semibold text-ink">{value}</div>
    </div>
  );
}
