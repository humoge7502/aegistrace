"use client";

import { useState } from "react";

import { runRegistration, webauthnSupported } from "@/lib/webauthn";
import { fmtDate } from "@/lib/trust";

export type PasskeyRow = {
  id: string; credential_id: string; name: string; transports: string[];
  aaguid: string; backed_up: boolean; sign_count: number;
  created_at: string | null; last_used_at: string | null;
};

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

export type UserRow = {
  id: string; email: string; name: string; role: string;
  mfa_enabled?: boolean; mfa_pending?: boolean; auth_provider: string;
  status: string; has_password: boolean; created_at: string | null; last_login_at: string | null;
};

export type MeInfo = {
  auth_type: string; role: string; key_name: string; user_id?: string | null;
  mfa_enabled?: boolean; mfa_pending?: boolean;
};

export type SessionRow = {
  id: string; user_id: string; email: string | null; created_at: string | null;
  expires_at: string | null; last_seen_at: string | null; user_agent: string;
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

export default function AdminClient({ org: initialOrg, keys: initialKeys, usage, audit, approvals: initialApprovals, users: initialUsers, sessions: initialSessions }: {
  org: OrgInfo; keys: ApiKeyRow[]; usage: UsageInfo; audit: AuditRow[]; approvals: ApprovalRow[];
  users: UserRow[]; sessions: SessionRow[];
}) {
  const [org, setOrg] = useState(initialOrg);
  const [orgName, setOrgName] = useState(initialOrg.name);
  const [retention, setRetention] = useState(initialOrg.effective.retention_days);
  const [allowContent, setAllowContent] = useState(initialOrg.effective.allow_content);
  const [requireApprovals, setRequireApprovals] = useState(initialOrg.effective.require_approvals);
  const [plan, setPlan] = useState(initialOrg.plan);
  const [approvals, setApprovals] = useState(initialApprovals);
  const [users, setUsers] = useState<UserRow[]>(initialUsers);
  const [sessions, setSessions] = useState<SessionRow[]>(initialSessions);
  const [newEmail, setNewEmail] = useState("");
  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState("viewer");
  const [newPassword, setNewPassword] = useState("");
  const [userNotice, setUserNotice] = useState<string | null>(null);
  const [me, setMe] = useState<MeInfo | null>(null);
  const [enroll, setEnroll] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [enrollCode, setEnrollCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [mfaPassword, setMfaPassword] = useState("");
  const [mfaNote, setMfaNote] = useState<string | null>(null);
  const [passkeys, setPasskeys] = useState<PasskeyRow[]>([]);
  const [passkeyName, setPasskeyName] = useState("Security key");
  const [passkeyNote, setPasskeyNote] = useState<string | null>(null);
  const [passkeySupported, setPasskeySupported] = useState(false);
  const [idp, setIdp] = useState<{ webauthn: boolean; saml: boolean; scim: boolean; oidc: string | null; sp_entity_id: string | null; acs_url: string | null } | null>(null);

  async function loadProviders() {
    setBusy(true); setError(null);
    try {
      const [w, s, o] = await Promise.all([
        fetch("/api/v1/auth/webauthn/config", { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
        fetch("/api/v1/auth/saml/config", { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
        fetch("/api/v1/auth/oidc/config", { cache: "no-store" }).then((r) => r.json()).catch(() => ({})),
      ]);
      const scim = Boolean((org as unknown as { identity_providers?: { scim_enabled?: boolean } }).identity_providers?.scim_enabled);
      setIdp({
        webauthn: Boolean(w.enabled),
        saml: Boolean(s.enabled),
        scim,
        sp_entity_id: s.sp_entity_id ?? null,
        acs_url: s.acs_url ?? null,
        oidc: o.enabled ? (o.issuer ?? "configured") : null,
      });
    } finally { setBusy(false); }
  }

  async function loadPasskeys() {
    setBusy(true); setError(null);
    try {
      const res = await fetch("/api/webauthn", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "passkeys" }),
      });
      const body = await res.json();
      if (res.ok) setPasskeys(Array.isArray(body) ? body : []);
      setPasskeySupported(webauthnSupported());
    } finally { setBusy(false); }
  }

  async function enrollPasskey() {
    setBusy(true); setError(null); setPasskeyNote(null);
    try {
      const optRes = await fetch("/api/webauthn", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "register-options" }),
      });
      const optBody = await optRes.json();
      if (!optRes.ok) {
        setError(typeof optBody.detail === "string" ? optBody.detail : "could not start passkey enrolment");
        return;
      }
      const credential = await runRegistration(optBody.options);
      const res = await fetch("/api/webauthn", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "register-verify", credential, name: passkeyName.trim() || "passkey" }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "passkey enrolment failed"); return; }
      setPasskeyNote("Passkey enrolled. You can now sign in with it on the login page.");
      await loadPasskeys();
    } catch (err) {
      setError(err instanceof Error ? err.message : "passkey enrolment failed");
    } finally { setBusy(false); }
  }

  async function deletePasskey(id: string) {
    setBusy(true); setError(null);
    try {
      await fetch("/api/webauthn", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "delete-passkey", id }),
      });
      setPasskeys((ps) => ps.filter((p) => p.id !== id));
    } finally { setBusy(false); }
  }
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

  async function loadMe() {
    setError(null);
    try {
      const res = await fetch("/api/backend/auth/me");
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "could not load account"); return; }
      setMe(body);
    } catch { setError("could not load account"); }
  }

  async function startMfaEnroll() {
    setBusy(true); setError(null); setMfaNote(null); setRecoveryCodes([]);
    try {
      const res = await fetch("/api/backend/auth/me/mfa/enroll", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "MFA enrollment failed"); return; }
      setEnroll({ secret: body.secret, otpauth_uri: body.otpauth_uri });
      setEnrollCode("");
    } finally { setBusy(false); }
  }

  async function activateMfa() {
    setBusy(true); setError(null);
    try {
      const res = await fetch("/api/backend/auth/me/mfa/activate", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: enrollCode.trim() }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "activation failed"); return; }
      setRecoveryCodes(body.recovery_codes ?? []);
      setEnroll(null); setEnrollCode("");
      setMfaNote("MFA is now enabled. Future password sign-ins require a code.");
      await loadMe();
    } finally { setBusy(false); }
  }

  async function disableMfa() {
    setBusy(true); setError(null);
    try {
      const res = await fetch("/api/backend/auth/me/mfa/disable", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: mfaPassword }),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "could not disable MFA"); return; }
      setMfaPassword(""); setRecoveryCodes([]); setMfaNote("MFA disabled.");
      await loadMe();
    } finally { setBusy(false); }
  }

  async function createUser(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null); setUserNotice(null);
    try {
      const payload: Record<string, string> = { email: newEmail, name: newName, role: newRole };
      if (newPassword) payload.password = newPassword;
      const res = await fetch("/api/backend/users", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "user creation failed (admin role required)"); return; }
      const { initial_password, ...user } = body;
      setUsers((us) => [...us, user]);
      setNewEmail(""); setNewName(""); setNewPassword("");
      setUserNotice(initial_password
        ? `User created. Temporary password (shown once): ${initial_password}`
        : "User created.");
    } finally { setBusy(false); }
  }

  async function updateUser(id: string, patch: Record<string, string>) {
    setBusy(true); setError(null); setUserNotice(null);
    try {
      const res = await fetch(`/api/backend/users/${id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "user update failed"); return; }
      setUsers((us) => us.map((u) => (u.id === id ? body : u)));
      if (patch.status === "disabled") {
        setSessions((ss) => ss.filter((s) => s.user_id !== id));
      }
    } finally { setBusy(false); }
  }

  async function resetUserPassword(id: string) {
    setBusy(true); setError(null); setUserNotice(null);
    try {
      const res = await fetch(`/api/backend/users/${id}/password`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}),
      });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "password reset failed"); return; }
      setSessions((ss) => ss.filter((s) => s.user_id !== id));
      setUserNotice(`Password reset. Temporary password (shown once): ${body.initial_password} · sessions revoked: ${body.sessions_revoked}`);
    } finally { setBusy(false); }
  }

  async function resetUserMfa(id: string) {
    setBusy(true); setError(null); setUserNotice(null);
    try {
      const res = await fetch(`/api/backend/users/${id}/mfa-reset`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      const body = await res.json();
      if (res.status === 202 && body.detail?.approval_id) {
        setUserNotice(`MFA reset requires two-person approval. Approval id: ${body.detail.approval_id} — approve it under Pending approvals, then repeat the reset.`);
        return;
      }
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "MFA reset failed"); return; }
      setUsers((us) => us.map((u) => (u.id === id ? body : u)));
      setSessions((ss) => ss.filter((s) => s.user_id !== id));
      setUserNotice("MFA reset for user; sessions revoked and lockout cleared.");
    } finally { setBusy(false); }
  }

  async function revokeSession(id: string) {
    setBusy(true); setError(null);
    try {
      const res = await fetch(`/api/backend/auth/sessions/${id}`, { method: "DELETE" });
      const body = await res.json();
      if (!res.ok) { setError(typeof body.detail === "string" ? body.detail : "session revoke failed"); return; }
      setSessions((ss) => ss.filter((s) => s.id !== id));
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

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">My security · two-factor authentication</h2></header>
        <div className="space-y-3 p-4 text-xs">
          {!me ? (
            <button type="button" disabled={busy} onClick={loadMe}
              className="rounded border border-hairline px-2.5 py-1 text-ink-dim hover:text-ink disabled:opacity-40">
              check my account
            </button>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <span className="mono text-ink-dim">{me.key_name}</span>
              <span className="rounded border border-hairline px-1.5 py-0.5 text-[10px] text-ink-faint">{me.auth_type} · {me.role}</span>
              <span className={me.mfa_enabled ? "text-trust" : "text-degraded"}>
                {me.mfa_enabled ? "MFA enabled" : me.mfa_pending ? "MFA enrollment pending" : "MFA not enabled"}
              </span>
              <button type="button" disabled={busy} onClick={loadMe} className="ml-auto text-[10px] text-ink-faint hover:text-ink">refresh</button>
            </div>
          )}
          {me && me.auth_type !== "session" ? (
            <p className="text-ink-faint">
              Sign in as a console user (email + password) to manage TOTP here; API keys cannot enroll MFA.
            </p>
          ) : null}
          {me && me.auth_type === "session" && !me.mfa_enabled ? (
            !enroll ? (
              <button type="button" disabled={busy} onClick={startMfaEnroll}
                className="rounded border border-accent/40 bg-accent/10 px-2.5 py-1.5 font-semibold text-accent disabled:opacity-40">
                Enable two-factor (TOTP)
              </button>
            ) : (
              <div className="space-y-2 rounded-lg border border-hairline bg-surface-2 p-3">
                <div>
                  <div className="microlabel">1 · secret (shown once)</div>
                  <div className="mono mt-1 break-all text-ink">{enroll.secret}</div>
                  <div className="mono mt-1 break-all text-[10px] text-ink-faint">{enroll.otpauth_uri}</div>
                </div>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="flex flex-col gap-1 text-ink-dim">2 · code from your app
                    <input value={enrollCode} onChange={(e) => setEnrollCode(e.target.value)} inputMode="numeric"
                      placeholder="123456"
                      className="mono w-28 rounded border border-hairline bg-canvas px-2 py-1 text-sm outline-none focus:border-accent/60" />
                  </label>
                  <button type="button" disabled={busy || enrollCode.trim().length < 6} onClick={activateMfa}
                    className="rounded bg-accent px-3 py-1.5 font-semibold text-canvas disabled:opacity-40">
                    Activate MFA
                  </button>
                </div>
              </div>
            )
          ) : null}
          {me && me.auth_type === "session" && me.mfa_enabled ? (
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-ink-dim">account password
                <input type="password" value={mfaPassword} onChange={(e) => setMfaPassword(e.target.value)}
                  className="w-48 rounded border border-hairline bg-canvas px-2 py-1 text-sm outline-none focus:border-accent/60" />
              </label>
              <button type="button" disabled={busy || !mfaPassword} onClick={disableMfa}
                className="rounded border border-untrust/40 px-2.5 py-1.5 text-untrust disabled:opacity-40">
                Disable MFA
              </button>
            </div>
          ) : null}
          {recoveryCodes.length > 0 ? (
            <div className="rounded-lg border border-accent/40 bg-accent/5 p-3">
              <div className="microlabel text-accent">recovery codes — shown once, store offline</div>
              <div className="mono mt-2 grid grid-cols-2 gap-1 sm:grid-cols-4">
                {recoveryCodes.map((c) => <span key={c}>{c}</span>)}
              </div>
            </div>
          ) : null}
          {mfaNote ? <p className="text-ink-dim">{mfaNote}</p> : null}
        </div>
      </section>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
          <h2 className="microlabel">My security · passkeys (WebAuthn)</h2>
          <button type="button" disabled={busy} onClick={loadPasskeys}
            className="rounded border border-hairline px-2.5 py-1 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">
            load my passkeys
          </button>
        </header>
        <div className="space-y-3 p-4 text-xs">
          {me && me.auth_type !== "session" ? (
            <p className="text-ink-faint">Sign in as a console user (email + password or passkey) to manage passkeys here; API keys cannot enrol passkeys.</p>
          ) : null}
          {passkeys.length > 0 ? (
            <ul className="space-y-2">
              {passkeys.map((p) => (
                <li key={p.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2">
                  <span className="font-medium text-ink">{p.name}</span>
                  <span className="mono text-[10px] text-ink-faint">sign_count {p.sign_count}</span>
                  <span className="text-[10px] text-ink-faint">created {fmtDate(p.created_at)}</span>
                  {p.last_used_at ? <span className="text-[10px] text-ink-faint">last used {fmtDate(p.last_used_at)}</span> : null}
                  <button type="button" disabled={busy} onClick={() => deletePasskey(p.id)}
                    className="ml-auto rounded border border-untrust/40 px-2 py-0.5 text-[10px] text-untrust disabled:opacity-40">
                    remove
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-ink-faint">No passkeys loaded. Click &quot;load my passkeys&quot; or enrol a new passkey below.</p>
          )}
          {passkeySupported ? (
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-ink-dim">passkey name
                <input value={passkeyName} onChange={(e) => setPasskeyName(e.target.value)}
                  className="w-44 rounded border border-hairline bg-canvas px-2 py-1 text-sm outline-none focus:border-accent/60" />
              </label>
              <button type="button" disabled={busy} onClick={enrollPasskey}
                className="rounded border border-accent/40 bg-accent/10 px-2.5 py-1.5 font-semibold text-accent disabled:opacity-40">
                Enrol passkey
              </button>
            </div>
          ) : (
            <p className="text-ink-faint">This browser does not support WebAuthn passkeys.</p>
          )}
          {passkeyNote ? <p className="text-trust">{passkeyNote}</p> : null}
        </div>
      </section>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
          <h2 className="microlabel">Identity providers (status)</h2>
          <button type="button" disabled={busy} onClick={loadProviders}
            className="rounded border border-hairline px-2.5 py-1 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">
            check providers
          </button>
        </header>
        <div className="space-y-2 p-4 text-xs">
          {!idp ? (
            <p className="text-ink-faint">Check which federated identity providers are configured (WebAuthn passkeys, OIDC, SAML 2.0 SP). SCIM provisioning is enabled at the backend deployment level (`AEGISTRACE_SCIM_ENABLED`) for Enterprise tenants.</p>
          ) : (
            <div className="grid gap-2 sm:grid-cols-3">
              <div className="rounded border border-hairline bg-surface-2 p-2">
                <div className="microlabel">WebAuthn / passkeys</div>
                <div className={idp.webauthn ? "text-trust" : "text-ink-faint"}>{idp.webauthn ? "enabled" : "disabled"}</div>
              </div>
              <div className="rounded border border-hairline bg-surface-2 p-2">
                <div className="microlabel">OIDC SSO</div>
                <div className={idp.oidc ? "text-trust" : "text-ink-faint"}>{idp.oidc ?? "not configured"}</div>
              </div>
              <div className="rounded border border-hairline bg-surface-2 p-2">
                <div className="microlabel">SAML 2.0 SP</div>
                <div className={idp.saml ? "text-trust" : "text-ink-faint"}>{idp.saml ? "enabled" : "not configured"}</div>
                {idp.saml && idp.acs_url ? <div className="mono mt-1 break-all text-[10px] text-ink-faint">ACS: {idp.acs_url}</div> : null}
              </div>
              <div className="rounded border border-hairline bg-surface-2 p-2">
                <div className="microlabel">SCIM 2.0</div>
                <div className={idp.scim ? "text-trust" : "text-ink-faint"}>{idp.scim ? "enabled" : "disabled"}</div>
              </div>
            </div>
          )}
        </div>
      </section>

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
        <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">Team · console users ({users.length})</h2></header>
        <div className="space-y-3 p-4">
          <form onSubmit={createUser} className="flex flex-wrap gap-2">
            <input required type="email" value={newEmail} onChange={(e) => setNewEmail(e.target.value)}
              placeholder="email@company.com"
              className="min-w-44 flex-1 rounded-lg border border-hairline bg-canvas px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
            <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="name (optional)"
              className="w-36 rounded-lg border border-hairline bg-canvas px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
            <select value={newRole} onChange={(e) => setNewRole(e.target.value)} aria-label="Role for new user"
              className="rounded-lg border border-hairline bg-canvas px-2.5 py-2 text-sm">
              <option value="viewer">viewer</option>
              <option value="operator">operator</option>
              <option value="admin">admin</option>
            </select>
            <input type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)}
              placeholder="password (optional, min 12)"
              className="w-44 rounded-lg border border-hairline bg-canvas px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent/60" />
            <button disabled={busy} type="submit" className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-canvas disabled:opacity-50">
              Add user
            </button>
          </form>
          {userNotice ? (
            <div className="rounded-lg border border-accent/40 bg-accent/5 p-3">
              <div className="microlabel text-accent">notice — copy now, shown once</div>
              <code className="mono mt-1 block break-all text-xs text-ink">{userNotice}</code>
            </div>
          ) : null}
          {users.length === 0 ? (
            <p className="text-xs text-ink-faint">
              No console users yet — access is via API keys only. Add users to give people individual
              accounts with password login (or SSO) and revocable sessions.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-hairline text-left text-ink-faint">
                    <th className="py-1.5 pr-3 font-medium">Email</th>
                    <th className="py-1.5 pr-3 font-medium">Name</th>
                    <th className="py-1.5 pr-3 font-medium">Role</th>
                    <th className="py-1.5 pr-3 font-medium">Login</th>
                    <th className="py-1.5 pr-3 font-medium">Status</th>
                    <th className="py-1.5 font-medium" />
                  </tr>
                </thead>
                <tbody>
                  {users.map((u) => (
                    <tr key={u.id} className="border-b border-hairline/50 last:border-0">
                      <td className="mono py-2 pr-3">{u.email}</td>
                      <td className="py-2 pr-3 text-ink-dim">{u.name || "—"}</td>
                      <td className="py-2 pr-3">
                        <select value={u.role} disabled={busy}
                          onChange={(e) => updateUser(u.id, { role: e.target.value })}
                          aria-label={`Role for ${u.email}`}
                          className="rounded border border-hairline bg-canvas px-1.5 py-0.5 text-[11px]">
                          <option value="viewer">viewer</option>
                          <option value="operator">operator</option>
                          <option value="admin">admin</option>
                        </select>
                      </td>
                      <td className="py-2 pr-3 text-ink-faint">{u.auth_provider} {u.has_password ? "· pw" : ""}</td>
                      <td className="py-2 pr-3">
                        <span className={u.status === "active" ? "text-trust" : "text-untrust"}>{u.status}</span>
                      </td>
                      <td className="py-2 text-right">
                        <span className="flex justify-end gap-1.5">
                          <button disabled={busy || !u.mfa_enabled} onClick={() => resetUserMfa(u.id)}
                            className="rounded border border-hairline px-2 py-0.5 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">reset MFA</button>
                          <button disabled={busy} onClick={() => resetUserPassword(u.id)}
                            className="rounded border border-hairline px-2 py-0.5 text-[10px] text-ink-dim hover:text-ink disabled:opacity-40">reset password</button>
                          <button disabled={busy}
                            onClick={() => updateUser(u.id, { status: u.status === "active" ? "disabled" : "active" })}
                            className="rounded border border-untrust/40 px-2 py-0.5 text-[10px] text-untrust disabled:opacity-40">
                            {u.status === "active" ? "disable" : "enable"}
                          </button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="text-[10px] text-ink-faint">
            Role changes apply immediately to existing sessions. Users sign in with email + password
            (or OIDC SSO); disabling a user or resetting their password revokes their sessions.
          </p>
        </div>
      </section>

      <section className="rounded-[10px] border border-hairline bg-surface">
        <header className="border-b border-hairline px-4 py-2.5"><h2 className="microlabel">Active user sessions ({sessions.length})</h2></header>
        <div className="space-y-2 p-4">
          {sessions.length === 0 ? (
            <p className="text-xs text-ink-faint">No active user sessions.</p>
          ) : (
            sessions.map((s) => (
              <div key={s.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-xs">
                <span className="mono text-ink-dim">{s.email ?? s.user_id}</span>
                <span className="text-ink-faint">created {fmtDate(s.created_at)}</span>
                <span className="text-ink-faint">expires {fmtDate(s.expires_at)}</span>
                {s.user_agent ? <span className="max-w-40 truncate text-[10px] text-ink-faint">{s.user_agent}</span> : null}
                <button disabled={busy} onClick={() => revokeSession(s.id)}
                  className="ml-auto rounded border border-untrust/40 px-2 py-0.5 text-[10px] text-untrust disabled:opacity-40">
                  revoke
                </button>
              </div>
            ))
          )}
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
