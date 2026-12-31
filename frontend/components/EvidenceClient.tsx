"use client";

import { useState } from "react";

import { fmtDate } from "@/lib/trust";

export type SigningKey = {
  key_id: string;
  algorithm: string;
  status: string;
  created_at: string | null;
  retired_at: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
  public_key_pem?: string;
};

type CheckResult = { valid: boolean; checked?: number; errors?: { seq: number; error: string }[]; floor_seq?: number; head_seq?: number };

const KEY_BADGE: Record<string, string> = {
  active: "border-trust/40 bg-trust/10 text-trust",
  retired: "border-unknown/40 bg-unknown/10 text-unknown",
  revoked: "border-untrust/40 bg-untrust/10 text-untrust",
};

export default function EvidenceClient({ initialKeys }: { initialKeys: SigningKey[] }) {
  const [keys, setKeys] = useState<SigningKey[]>(initialKeys);
  const [chain, setChain] = useState<{ valid: boolean; raw_events: CheckResult; audit_log: CheckResult } | null>(null);
  const [auditCheck, setAuditCheck] = useState<CheckResult | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function verifyChains() {
    setBusy(true); setError(null);
    try {
      const res = await fetch("/api/backend/evidence/chain/verify");
      const body = await res.json();
      if (!res.ok) { setError(body.detail ?? "verification failed"); return; }
      setChain(body);
    } finally { setBusy(false); }
  }

  async function verifyAudit() {
    setBusy(true); setError(null);
    try {
      const res = await fetch("/api/backend/audit/verify");
      const body = await res.json();
      if (!res.ok) { setError(body.detail ?? "verification failed (admin role required)"); return; }
      setAuditCheck(body);
    } finally { setBusy(false); }
  }

  async function rotate() {
    setBusy(true); setError(null); setMessage(null);
    try {
      const res = await fetch("/api/backend/keys/rotate", { method: "POST" });
      const body = await res.json();
      if (!res.ok) { setError(body.detail ?? "rotation failed (admin role required)"); return; }
      setKeys((ks) => [body, ...ks.map((k) => (k.status === "active" ? { ...k, status: "retired", retired_at: new Date().toISOString() } : k))]);
      setMessage(`New active signing key: ${body.key_id}. Old certificates keep verifying (retired).`);
    } finally { setBusy(false); }
  }

  async function revoke(keyId: string) {
    const reason = window.prompt(`Revoke signing key ${keyId}? Certificates it signed will no longer verify.\nReason:`) ?? "";
    if (!window.confirm(`Revoke ${keyId}? This cannot be undone.`)) return;
    setBusy(true); setError(null);
    try {
      const res = await fetch(`/api/backend/keys/${keyId}/revoke`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: reason || "revoked by admin" }),
      });
      const body = await res.json();
      if (!res.ok) { setError(body.detail ?? "revoke failed"); return; }
      setKeys((ks) => ks.map((k) => (k.key_id === keyId ? body : k)));
      setMessage(`Key ${keyId} revoked.`);
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-4">
      {error ? <p role="alert" className="text-xs text-untrust">{error}</p> : null}
      {message ? <p className="text-xs text-trust">{message}</p> : null}

      <div className="flex flex-wrap gap-2">
        <button disabled={busy} onClick={verifyChains}
          className="rounded-lg border border-accent/40 bg-accent/10 px-3 py-1.5 text-xs font-semibold text-accent disabled:opacity-40">
          verify event + audit hash chains
        </button>
        <button disabled={busy} onClick={verifyAudit}
          className="rounded-lg border border-hairline px-3 py-1.5 text-xs text-ink-dim hover:text-ink disabled:opacity-40">
          verify audit chain (admin)
        </button>
        <button disabled={busy} onClick={rotate}
          className="rounded-lg border border-hairline px-3 py-1.5 text-xs text-ink-dim hover:text-ink disabled:opacity-40">
          rotate signing key
        </button>
      </div>

      {chain ? (
        <div className={`rounded-lg border px-3 py-2 text-xs ${chain.valid ? "border-trust/40 bg-trust/5 text-trust" : "border-untrust/40 bg-untrust/5 text-untrust"}`}>
          {chain.valid ? "Chains valid" : "CHAIN VERIFICATION FAILED"} ·
          raw events checked {chain.raw_events.checked ?? 0} (floor seq {chain.raw_events.floor_seq ?? 0}, head {chain.raw_events.head_seq ?? 0}) ·
          audit rows checked {chain.audit_log.checked ?? 0}
          {chain.raw_events.errors && chain.raw_events.errors.length > 0 ? (
            <ul className="mt-1 list-inside list-disc">
              {chain.raw_events.errors.slice(0, 5).map((e, i) => <li key={i}>seq {e.seq}: {e.error}</li>)}
            </ul>
          ) : null}
        </div>
      ) : null}
      {auditCheck ? (
        <div className={`rounded-lg border px-3 py-2 text-xs ${auditCheck.valid ? "border-trust/40 bg-trust/5 text-trust" : "border-untrust/40 bg-untrust/5 text-untrust"}`}>
          Audit chain {auditCheck.valid ? "valid" : "INVALID"} · {auditCheck.checked ?? 0} rows
        </div>
      ) : null}

      <div className="overflow-x-auto rounded-[10px] border border-hairline bg-surface">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-hairline text-left">
              <th className="microlabel px-3 py-2">Key id</th>
              <th className="microlabel px-3 py-2">Status</th>
              <th className="microlabel px-3 py-2">Created</th>
              <th className="microlabel px-3 py-2">Public key</th>
              <th className="microlabel px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {keys.map((k) => (
              <tr key={k.key_id} className="border-b border-hairline/50 last:border-0">
                <td className="mono px-3 py-2.5 text-xs text-accent">{k.key_id}</td>
                <td className="px-3 py-2.5">
                  <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${KEY_BADGE[k.status] ?? ""}`}>
                    {k.status}
                  </span>
                  {k.revoked_reason ? <div className="mt-1 text-[10px] text-ink-faint">{k.revoked_reason}</div> : null}
                </td>
                <td className="px-3 py-2.5 text-xs text-ink-faint">{fmtDate(k.created_at)}</td>
                <td className="px-3 py-2.5">
                  <details>
                    <summary className="cursor-pointer text-xs text-ink-dim">PEM</summary>
                    <pre className="mono mt-1 max-h-32 overflow-auto rounded border border-hairline bg-canvas p-2 text-[10px]">{k.public_key_pem ?? "—"}</pre>
                  </details>
                </td>
                <td className="px-3 py-2.5 text-right">
                  {k.status === "retired" ? (
                    <button disabled={busy} onClick={() => revoke(k.key_id)}
                      className="rounded border border-untrust/40 bg-untrust/10 px-2 py-1 text-[10px] font-semibold text-untrust disabled:opacity-40">
                      revoke
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-xs leading-relaxed text-ink-faint">
        Independent verification needs only a public key and a certificate/bundle JSON file:{" "}
        <code className="mono">pip install &quot;aegistrace[verify]&quot;</code> then{" "}
        <code className="mono">aegistrace-verify bundle bundle.json --public-key operator.pem</code>.
        Export a signed bundle from any execution&apos;s Evidence section. Public keys are also served
        unauthenticated at <code className="mono">/api/v1/keys/public</code>.
      </p>
    </div>
  );
}
