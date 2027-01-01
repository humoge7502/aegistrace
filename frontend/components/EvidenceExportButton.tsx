"use client";

import { useState } from "react";

export default function EvidenceExportButton({ executionId }: { executionId: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function download() {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`/api/backend/executions/${encodeURIComponent(executionId)}/evidence`);
      if (!res.ok) {
        setError(`export failed (HTTP ${res.status})`);
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `aegistrace-evidence-${executionId}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch {
      setError("export failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="inline-flex flex-col items-end">
      <button
        type="button"
        disabled={busy}
        onClick={download}
        className="rounded-lg border border-hairline px-3 py-1.5 text-xs text-ink-dim hover:border-accent/60 hover:text-accent disabled:opacity-40"
      >
        {busy ? "building bundle…" : "export evidence bundle"}
      </button>
      {error ? <span role="alert" className="mt-1 text-[10px] text-untrust">{error}</span> : null}
    </span>
  );
}
