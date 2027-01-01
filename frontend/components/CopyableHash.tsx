"use client";

/**
 * Copy-to-clipboard hash display. Client component: it attaches an onClick handler, so it
 * must not live in the server-safe ui.tsx module (React refuses to serialize event handlers
 * from a Server Component — v0.10 audit: /app/executions/[id] threw when a digest or
 * fingerprint was rendered).
 */
export default function CopyableHash({ value, short }: { value: string | null | undefined; short?: boolean }) {
  if (!value) return <span className="mono text-ink-faint">—</span>;
  const shown = short && value.length > 20 ? `${value.slice(0, 12)}…${value.slice(-6)}` : value;
  return (
    <button
      type="button"
      title={`${value} (click to copy)`}
      aria-label={`Copy hash ${value}`}
      onClick={() => { void navigator.clipboard?.writeText(value); }}
      className="mono inline-flex max-w-full items-center gap-1 rounded px-1 py-0.5 text-left text-ink-dim hover:bg-surface-2 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
    >
      <span className="truncate">{shown}</span>
    </button>
  );
}
