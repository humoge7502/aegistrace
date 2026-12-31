"use client";

import { useState } from "react";

import { fmtDate } from "@/lib/trust";

export type ApiKeyRow = {
  id: string; name: string; prefix: string; role: string; description: string | null;
  created_at: string | null; revoked_at: string | null; expires_at: string | null;
  last_used_at: string | null; rotated_from_id: string | null; active: boolean;
};

export type OrgInfo = {
  id: string; name: string; plan: string; plan_name: string;
  settings: Record<string, unknown>;
  effective: { retention_days: number; allow_content: boolean; require_approvals: boolean };
  limits: Record<string, number | null>;
  features: Record<string, boolean>;
};

export type ApprovalRow = {
  id: string; kind: string; payload: Record<string, unknown>; payload_hash: string;
  reason: string; status: string; requested_by: string; decided_by: string | null;
  decision_note: string; created_at: string | null;
};

const PLANS: { value: string; label: string }[] = [
  { value: "community", label: "Community" },
  { value: "professional", label: "Professional" },
  { value: "enterprise", label: "Enterprise" },
];

export type UsageInfo = {
  days: number;
  totals: Record<string, number>;
  daily: { day: string }[];
  plan: string;
};

export type AuditRow = {
  id: string; actor: string; action: string; object_kind: string; object_id: string;
  created_at: string; chain_seq: number | null;
};

export default function AdminClient({ org: initialOrg, keys: initialKeys, usage, audit, approvals: initialApprovals }: {
  org: OrgInfo; keys: ApiKeyRow[]; usage: UsageInfo; audit: AuditRow[]; approvals: ApprovalRow[];
}) {
  const [org, setOrg] = useState(initialOrg);
  const [orgName, setOrgName] = useState(initialOrg.name);
  const [retention, setRetention] = useState(initialOrg.effective.retention_days);
  const [allowContent, setAllowContent] = useState(initialOrg.effective.allow_content);
  const [requireApprovals, setRequireApprovals] = useState(initialOrg.effective.require_approvals);
  const [plan, setPlan] = useState(initialOrg.plan);
  const [approvals, setApprovals] = useState(initialApprovals);
  const [keys, setKeys] = useState(initialKeys);
  const [keyName, setKeyName] = useState("");
  const [keyRole, setKeyRole] = useState("agent");
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [retentionResult, setRetentionResult] = useState<string | null>(null);

  async function saveOrg(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null); setMessage(null);
    try {
      const res = await fetch("/api/backend/org", {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: orgName, retention_days: retention, allow_content: allowContent, require_approvals: requireApprovals }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "save failed (admin role required)"); return; }
      setOrg(body);
      setMessage("Organisation settings saved.");
    } finally { setBusy(false); }
  }

  async function switchPlan() {
    setBusy(true); setError(null); setMessage(null);
    try {
      const res = await fetch("/api/backend/admin/plan", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "plan switch failed (admin role required)"); return; }
      setOrg(body);
      setPlan(body.plan);
      setMessage(`Plan set to ${body.plan_name}. (Billing-ready switch; no payment processing is active.)`);
    } finally { setBusy(false); }
  }

  async function decideApproval(id: string, approve: boolean) {
    setBusy(true); setError(null); setMessage(null);
    try {
      const res = await fetch(`/api/backend/approvals/${id}/decide`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approve, note: "" }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "decision failed"); return; }
      setApprovals((as) => as.filter((a) => a.id !== id));
      setMessage(`Approval ${approve ? "granted" : "rejected"}.`);
    } finally { setBusy(false); }
  }

  async function createKey(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null); setMessage(null); setCreatedKey(null);
    try {
      const res = await fetch("/api/backend/auth/keys", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: keyName, role: keyRole }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "key creation failed"); return; }
      setCreatedKey(body.key);
      setKeys((ks) => [{
        id: body.id, name: keyName, prefix: body.prefix, role: body.role, description: null,
        created_at: new Date().toISOString(), revoked_at: null, expires_at: body.expires_at ?? null,
        last_used_at: null, rotated_from_id: null, active: true,
      }, ...ks]);
      setKeyName("");
    } finally { setBusy(false); }
  }

  async function keyAction(id: string, action: "rotate" | "revoke") {
    setBusy(true); setError(null); setMessage(null); setCreatedKey(null);
    try {
      const res = await fetch(`/api/backend/auth/keys/${id}/${action}`, { method: "POST" });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : `${action} failed`); return; }
      if (action === "rotate") {
        setCreatedKey(body.key);
        setKeys((ks) => [
          {
            id: body.id, name: ks.find((k) => k.id === id)?.name ?? "key", prefix: body.prefix,
            role: body.role, description: null, created_at: new Date().toISOString(), revoked_at: null,
            expires_at: null, last_used_at: null, rotated_from_id: id, active: true,
          },
          ...ks.map((k) => (k.id === id ? { ...k, revoked_at: new Date().toISOString(), active: false } : k)),
        ]);
        setMessage("Key rotated. Old key revoked — copy the new key now.");
      } else {
        setKeys((ks) => ks.map((k) => (k.id === id ? body : k)));
        setMessage("Key revoked.");
      }
    } finally { setBusy(false); }
  }

  async function runRetention(dryRun: boolean) {
    setBusy(true); setError(null); setRetentionResult(null);
    try {
      const res = await fetch(`/api/backend/admin/retention/run?dry_run=${dryRun ? "true" : "false"}`, { method: "POST" });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "retention failed (admin required)"); return; }
      const t = body.tenants?.[0];
      setRetentionResult(
        dryRun
          ? `dry run: ${t?.candidate_events ?? 0} event(s) older than ${body.retention_days ?? t?.retention_days} days would be deleted`
          : `deleted ${body.deleted_total ?? 0} event(s); chain floor seq now ${t?.floor_seq ?? 0}`,
      );
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-5">
      {error ? <p role="alert" className="text-xs text-untrust">{error}</p> : null}
      {message ? <p className="text-xs text-trust">{message}</p> : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-[10px] border border-hairline bg-surface">
          <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">Organisation & plan</h2></header>
          <form onSubmit={saveOrg} className="space-y-3 p-4">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded border border-accent/40 bg-accent/10 px-2 py-0.5 font-semibold text-accent">{org.plan_name}</span>
              <span className="text-ink-faint">retention max {org.limits.retention_days_max ?? "∞"} days · keys max {org.limits.api_keys_max ?? "∞"}</span>
            </div>
            <label className="block text-xs text-ink-dim">
              organisation name
              <input value={orgName} onChange={(e) => setOrgName(e.target.value)}
                className="mt-1 w-full rounded-lg border border-hairline bg-canvas px-3 py-1.5 text-sm outline-none focus:border-accent/60" />
            </label>
            <label className="block text-xs text-ink-dim">
              raw-event retention (days)
              <input type="number" min={1} max={3650} value={retention}
                onChange={(e) => setRetention(Number(e.target.value))}
                className="mt-1 w-32 rounded-lg border border-hairline bg-canvas px-3 py-1.5 text-sm outline-none focus:border-accent/60" />
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-dim">
              <input type="checkbox" checked={allowContent} onChange={(e) => setAllowContent(e.target.checked)} />
              allow raw content capture (privacy opt-in; hashed by default)
            </label>
            <label className="flex items-center gap-2 text-xs text-ink-dim">
              <input type="checkbox" checked={requireApprovals} onChange={(e) => setRequireApprovals(e.target.checked)} />
              require two-person approval for high-risk admin actions (erase, key revoke/rotate, signing-key rotate/revoke, policy update, retention enforcement)
            </label>
            <div className="flex flex-wrap items-center gap-2 border-t border-hairline pt-3 text-xs">
              <span className="microlabel">plan</span>
              <select value={plan} onChange={(e) => setPlan(e.target.value)} aria-label="Plan"
                className="rounded border border-hairline bg-canvas px-2 py-1 text-xs">
                {PLANS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
              </select>
              <button type="button" disabled={busy || plan === org.plan} onClick={switchPlan}
                className="rounded border border-hairline px-2.5 py-1 text-[11px] text-ink-dim hover:text-ink disabled:opacity-40">
                switch plan
              </button>
              <span className="text-[10px] text-ink-faint">billing-ready switch · no payment processing</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button disabled={busy} type="submit"
                className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-canvas disabled:opacity-50">Save</button>
              <button type="button" disabled={busy} onClick={() => runRetention(true)}
                className="rounded border border-hairline px-2.5 py-1.5 text-xs text-ink-dim hover:text-ink disabled:opacity-40">retention dry run</button>
              <button type="button" disabled={busy} onClick={() => runRetention(false)}
                className="rounded border border-quarantined/40 bg-quarantined/10 px-2.5 py-1.5 text-xs text-quarantined disabled:opacity-40">enforce retention</button>
            </div>
            {retentionResult ? <p className="text-xs text-ink-dim">{retentionResult}</p> : null}
          </form>
        </section>

        <section className="rounded-[10px] border border-hairline bg-surface">
          <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">Usage · last {usage.days} days</h2></header>
          <div className="grid grid-cols-2 gap-2 p-4 sm:grid-cols-3">
            {Object.entries(usage.totals).map(([k, v]) => (
              <div key={k} className="rounded-lg border border-hairline bg-surface-2 px-3 py-2">
                <div className="microlabel">{k.replace(/_/g, " ")}</div>
                <div className="mono mt-1 text-lg font-semibold tnum">{v}</div>
              </div>
            ))}
          </div>
          <p className="px-4 pb-3 text-[10px] text-ink-faint">
            Billing-ready metering; no payment processing is active. Plan: {org.plan}.
          </p>
        </section>
      </div>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">API keys</h2></header>
        <div className="space-y-3 p-4">
          <form onSubmit={createKey} className="flex flex-wrap gap-2">
            <input required value={keyName} onChange={(e) => setKeyName(e.target.value)} placeholder="key name (e.g. prod-collector)"
              className="min-w-40 flex-1 rounded-lg border border-hairline bg-canvas px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
            <select value={keyRole} onChange={(e) => setKeyRole(e.target.value)} aria-label="Role"
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-2 text-sm">
              <option value="agent">agent (ingest-only)</option>
              <option value="viewer">viewer</option>
              <option value="operator">operator</option>
              <option value="admin">admin</option>
            </select>
            <button disabled={busy} type="submit" className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-canvas disabled:opacity-50">
              Create key
            </button>
          </form>
          {createdKey ? (
            <div className="rounded-lg border border-accent/40 bg-accent/5 p-3">
              <div className="microlabel text-accent">key — copy now, shown once</div>
              <code className="mono mt-1 block break-all text-xs text-ink">{createdKey}</code>
            </div>
          ) : null}
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-hairline text-left text-ink-faint">
                  <th className="py-1.5 pr-3 font-medium">Name</th>
                  <th className="py-1.5 pr-3 font-medium">Role</th>
                  <th className="py-1.5 pr-3 font-medium">Prefix</th>
                  <th className="py-1.5 pr-3 font-medium">Last used</th>
                  <th className="py-1.5 pr-3 font-medium">Status</th>
                  <th className="py-1.5 font-medium" />
                </tr>
              </thead>
              <tbody>
                {keys.map((k) => (
                  <tr key={k.id} className="border-b border-hairline/50 last:border-0">
                    <td className="py-2 pr-3">{k.name}</td>
                    <td className="mono py-2 pr-3">{k.role}</td>
                    <td className="mono py-2 pr-3 text-ink-faint">{k.prefix}…</td>
                    <td className="py-2 pr-3 text-ink-faint">{fmtDate(k.last_used_at)}</td>
                    <td className="py-2 pr-3">
                      <span className={k.active ? "text-trust" : "text-untrust"}>{k.active ? "active" : "revoked"}</span>
                    </td>
                    <td className="py-2 text-right">
                      {k.active ? (
                        <span className="flex justify-end gap-1.5">
                          <button disabled={busy} onClick={() => keyAction(k.id, "rotate")}
                            className="rounded border border-hairline px-2 py-0.5 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">rotate</button>
                          <button disabled={busy} onClick={() => keyAction(k.id, "revoke")}
                            className="rounded border border-untrust/40 px-2 py-0.5 text-[10px] text-untrust disabled:opacity-40">revoke</button>
                        </span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="border-b border-hairline px-4 py-2.5">
          <h2 className="microlabel">Pending approvals · two-person control</h2>
        </header>
        <div className="space-y-2 p-4">
          {approvals.length === 0 ? (
            <p className="text-xs text-ink-faint">
              No pending approval requests. With &quot;require two-person approval&quot; enabled, guarded
              actions return 202 with an approval id; a different admin key approves or rejects it here.
            </p>
          ) : (
            approvals.map((a) => (
              <div key={a.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs">
                <span className="rounded border border-degraded/40 bg-degraded/10 px-1.5 py-0.5 text-[10px] font-semibold text-degraded">
                  pending
                </span>
                <span className="mono text-accent">{a.kind}</span>
                <span className="text-ink-faint">by {a.requested_by}</span>
                <span className="mono text-[10px] text-ink-faint">{a.payload_hash.slice(0, 22)}…</span>
                {a.reason ? <span className="text-ink-dim">— {a.reason}</span> : null}
                <span className="ml-auto flex gap-1.5">
                  <button disabled={busy} onClick={() => decideApproval(a.id, true)}
                    className="rounded border border-trust/40 bg-trust/10 px-2 py-0.5 text-[10px] font-semibold text-trust disabled:opacity-40">
                    approve
                  </button>
                  <button disabled={busy} onClick={() => decideApproval(a.id, false)}
                    className="rounded border border-untrust/40 bg-untrust/10 px-2 py-0.5 text-[10px] font-semibold text-untrust disabled:opacity-40">
                    reject
                  </button>
                </span>
              </div>
            ))
          )}
          <p className="text-[10px] text-ink-faint">
            You cannot decide a request created with your own API key — the validator rejects self-approval.
          </p>
        </div>
      </section>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">Audit trail (hash-chained) · latest {audit.length}</h2></header>
        <div className="p-4">
          {audit.length === 0 ? <p className="text-xs text-ink-faint">No audit entries (admin role required to read).</p> : (
            <ul className="space-y-1.5">
              {audit.slice(0, 20).map((a) => (
                <li key={a.id} className="flex flex-wrap items-center gap-2 rounded border border-hairline bg-surface-2 px-2.5 py-1.5 text-xs">
                  <span className="mono text-ink-faint">#{a.chain_seq ?? "—"}</span>
                  <span className="mono text-ink-dim">{a.action}</span>
                  <span className="text-ink-faint">by {a.actor}</span>
                  <span className="ml-auto text-[10px] text-ink-faint">{fmtDate(a.created_at)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}
