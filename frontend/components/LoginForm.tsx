"use client";

import { useRouter } from "next/navigation";
import { useState, useSyncExternalStore } from "react";

import { runAssertion, webauthnSupported } from "@/lib/webauthn";

export default function LoginForm({
  oidcEnabled = false,
  initialError = null,
}: {
  oidcEnabled?: boolean;
  initialError?: string | null;
}) {
  const router = useRouter();
  const [mode, setMode] = useState<"key" | "password" | "passkey">("key");
  const [apiKey, setApiKey] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [needsTotp, setNeedsTotp] = useState(false);
  const [totpCode, setTotpCode] = useState("");
  const [error, setError] = useState<string | null>(initialError);
  const [busy, setBusy] = useState(false);
  const passkeyAvailable = useSyncExternalStore(
    () => () => {},
    () => webauthnSupported(),
    () => false,
  );

  async function passkeySignIn(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const optRes = await fetch("/api/webauthn", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "login-options", email: email.trim() || undefined }),
      });
      const optBody = await optRes.json();
      if (!optRes.ok) {
        setError(typeof optBody.detail === "string" ? optBody.detail : "could not start passkey sign-in");
        return;
      }
      const assertion = await runAssertion(optBody.options);
      const res = await fetch("/api/webauthn", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "login-verify", credential: assertion }),
      });
      const body = await res.json();
      if (!res.ok || !body.ok) {
        setError(body.error ?? "passkey sign-in failed");
        return;
      }
      router.push("/app");
    } catch (err) {
      setError(err instanceof Error ? err.message : "passkey sign-in failed");
    } finally {
      setBusy(false);
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      let payload: Record<string, string>;
      if (mode === "key") {
        payload = { apiKey };
      } else {
        payload = { email, password };
        const code = totpCode.trim();
        if (needsTotp && code) {
          if (/^\d{6}$/.test(code)) payload.totp_code = code;
          else payload.recovery_code = code;
        }
      }
      const res = await fetch("/api/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok || !body.ok) {
        if (body.error === "totp_required") {
          setNeedsTotp(true);
          setError("Enter the 6-digit code from your authenticator app, or a recovery code.");
          return;
        }
        setError(body.error ?? "sign-in failed");
        return;
      }
      router.push("/app");
    } catch {
      setError("could not reach the sign-in endpoint");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-7">
      <div className="flex rounded-lg border border-hairline bg-surface p-1 text-xs" role="tablist" aria-label="Sign-in method">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "key"}
          onClick={() => { setMode("key"); setNeedsTotp(false); setTotpCode(""); setError(null); }}
          className={`flex-1 rounded-md px-3 py-1.5 font-medium transition-colors ${
            mode === "key" ? "bg-surface-2 text-ink" : "text-ink-faint hover:text-ink-dim"
          }`}
        >
          API key
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "password"}
          onClick={() => { setMode("password"); setNeedsTotp(false); setTotpCode(""); setError(null); }}
          className={`flex-1 rounded-md px-3 py-1.5 font-medium transition-colors ${
            mode === "password" ? "bg-surface-2 text-ink" : "text-ink-faint hover:text-ink-dim"
          }`}
        >
          Email &amp; password
        </button>
        {passkeyAvailable ? (
          <button
            type="button"
            role="tab"
            aria-selected={mode === "passkey"}
            onClick={() => { setMode("passkey"); setNeedsTotp(false); setTotpCode(""); setError(null); }}
            className={`flex-1 rounded-md px-3 py-1.5 font-medium transition-colors ${
              mode === "passkey" ? "bg-surface-2 text-ink" : "text-ink-faint hover:text-ink-dim"
            }`}
          >
            Passkey
          </button>
        ) : null}
      </div>

      {mode === "passkey" ? (
        <form onSubmit={passkeySignIn} className="mt-3 rounded-[10px] border border-hairline bg-surface p-5">
          <label htmlFor="passkey-email" className="microlabel">Email (optional — narrows to your passkeys)</label>
          <input
            id="passkey-email"
            type="email"
            autoComplete="username webauthn"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@company.com"
            className="mt-2 w-full rounded-lg border border-hairline bg-canvas px-3 py-2.5 text-sm outline-none transition-colors placeholder:text-ink-faint focus:border-accent/60"
          />
          {error ? (
            <p id="login-error" role="alert" className="mt-3 rounded-lg border border-untrust/40 bg-untrust/10 px-3 py-2 text-xs text-untrust">
              {error}
            </p>
          ) : null}
          <button
            type="submit"
            disabled={busy}
            className="mt-4 w-full rounded-lg bg-accent py-2.5 text-sm font-semibold text-canvas transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            {busy ? "Waiting for authenticator…" : "Sign in with passkey"}
          </button>
          <p className="mono mt-4 text-center text-[10px] text-ink-faint">
            phishing-resistant · hardware or platform authenticator · server-verified origin
          </p>
        </form>
      ) : (
      <form onSubmit={submit} className="mt-3 rounded-[10px] border border-hairline bg-surface p-5">
        {mode === "key" ? (
          <>
            <label htmlFor="apiKey" className="microlabel">API key</label>
            <input
              id="apiKey"
              type="password"
              autoComplete="off"
              required
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder="at_…"
              aria-describedby={error ? "login-error" : undefined}
              className="mono mt-2 w-full rounded-lg border border-hairline bg-canvas px-3 py-2.5 text-sm outline-none transition-colors placeholder:text-ink-faint focus:border-accent/60"
            />
          </>
        ) : (
          <>
            <label htmlFor="email" className="microlabel">Email</label>
            <input
              id="email"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@company.com"
              aria-describedby={error ? "login-error" : undefined}
              className="mt-2 w-full rounded-lg border border-hairline bg-canvas px-3 py-2.5 text-sm outline-none transition-colors placeholder:text-ink-faint focus:border-accent/60"
            />
            <label htmlFor="password" className="microlabel mt-3 block">Password</label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••••••"
              aria-describedby={error ? "login-error" : undefined}
              className="mt-2 w-full rounded-lg border border-hairline bg-canvas px-3 py-2.5 text-sm outline-none transition-colors placeholder:text-ink-faint focus:border-accent/60"
            />
            {needsTotp ? (
              <>
                <label htmlFor="totp" className="microlabel mt-3 block">Authentication code</label>
                <input
                  id="totp"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  required
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  placeholder="123456 or recovery code"
                  aria-describedby={error ? "login-error" : undefined}
                  className="mono mt-2 w-full rounded-lg border border-hairline bg-canvas px-3 py-2.5 text-sm outline-none transition-colors placeholder:text-ink-faint focus:border-accent/60"
                />
              </>
            ) : null}
          </>
        )}
        {error ? (
          <p id="login-error" role="alert" className="mt-3 rounded-lg border border-untrust/40 bg-untrust/10 px-3 py-2 text-xs text-untrust">
            {error}
          </p>
        ) : null}
        <button
          type="submit"
          disabled={busy}
          className="mt-4 w-full rounded-lg bg-accent py-2.5 text-sm font-semibold text-canvas transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {busy ? "Verifying…" : "Sign in"}
        </button>
        <p className="mono mt-4 text-center text-[10px] text-ink-faint">
          credentials validated server-side · httpOnly cookie · no client-side secrets
        </p>
      </form>
      )}

      {oidcEnabled ? (
        <>
          <div className="my-4 flex items-center gap-3 text-[10px] uppercase tracking-widest text-ink-faint">
            <span className="h-px flex-1 bg-hairline" />
            or
            <span className="h-px flex-1 bg-hairline" />
          </div>
          <a
            href="/api/oidc/start"
            className="block w-full rounded-lg border border-hairline bg-surface px-4 py-2.5 text-center text-sm font-medium text-ink transition-colors hover:border-accent/50"
          >
            Sign in with SSO
          </a>
          <p className="mt-2 text-center text-[10px] text-ink-faint">
            Single sign-on via your organisation&apos;s OIDC provider (Enterprise plan).
          </p>
        </>
      ) : null}
    </div>
  );
}
