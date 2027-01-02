import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { BACKEND_URL, KEY_COOKIE } from "@/lib/api";
import { forbiddenOrigin, originAllowed } from "@/lib/origin";

function setSessionCookie(store: Awaited<ReturnType<typeof cookies>>, value: string, maxAge: number) {
  store.set(KEY_COOKIE, value, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge,
    secure: process.env.NODE_ENV === "production",
  });
}

// Proxy the browser WebAuthn ceremony to the backend and mirror /api/session cookie handling.
// POST body: { action: "login-options", email? } | { action: "login-verify", credential }
//            | { action: "register-options" } | { action: "register-verify", credential, name }
//            | { action: "passkeys" } (GET list) | { action: "delete-passkey", id }
export async function POST(req: Request) {
  if (!originAllowed(req)) return forbiddenOrigin();
  const body = await req.json().catch(() => null);
  const action = typeof body?.action === "string" ? body.action : "";

  if (action === "login-options") {
    const email = typeof body.email === "string" && body.email.trim() ? `?email=${encodeURIComponent(body.email.trim())}` : "";
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/webauthn/login/options${email}`, {
      method: "POST",
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({}));
    return NextResponse.json(data, { status: res.status });
  }

  if (action === "login-verify") {
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/webauthn/login/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ credential: body.credential }),
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.session_token) {
      const status = res.status === 429 ? 429 : 401;
      return NextResponse.json(
        { ok: false, error: typeof data.detail === "string" ? data.detail : "passkey sign-in failed" },
        { status },
      );
    }
    const store = await cookies();
    setSessionCookie(store, data.session_token, 60 * 60 * 12);
    return NextResponse.json({
      ok: true,
      role: data.user?.role,
      tenant: data.tenant_id,
      auth_method: "webauthn",
    });
  }

  // Authenticated actions require a signed-in cookie session.
  const store = await cookies();
  const key = store.get(KEY_COOKIE)?.value;
  if (!key) return NextResponse.json({ error: "not signed in" }, { status: 401 });

  if (action === "register-options") {
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/webauthn/register/options`, {
      method: "POST",
      headers: { "X-API-Key": key, "Content-Type": "application/json" },
      cache: "no-store",
    });
    return NextResponse.json(await res.json().catch(() => ({})), { status: res.status });
  }

  if (action === "register-verify") {
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/webauthn/register/verify`, {
      method: "POST",
      headers: { "X-API-Key": key, "Content-Type": "application/json" },
      body: JSON.stringify({ credential: body.credential, name: body.name ?? "passkey" }),
      cache: "no-store",
    });
    return NextResponse.json(await res.json().catch(() => ({})), { status: res.status });
  }

  if (action === "passkeys") {
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/webauthn/passkeys`, {
      method: "GET",
      headers: { "X-API-Key": key },
      cache: "no-store",
    });
    return NextResponse.json(await res.json().catch(() => []), { status: res.status });
  }

  if (action === "delete-passkey" && typeof body.id === "string") {
    const res = await fetch(
      `${BACKEND_URL}/api/v1/auth/webauthn/passkeys/${encodeURIComponent(body.id)}`,
      { method: "DELETE", headers: { "X-API-Key": key }, cache: "no-store" },
    );
    return NextResponse.json(await res.json().catch(() => ({})), { status: res.status });
  }

  return NextResponse.json({ error: "unknown action" }, { status: 400 });
}
