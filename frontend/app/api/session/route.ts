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

export async function POST(req: Request) {
  if (!originAllowed(req)) return forbiddenOrigin();
  const body = await req.json().catch(() => null);

  // 1) API key sign-in (machine keys, admins, agents)
  if (typeof body?.apiKey === "string") {
    const key = body.apiKey.trim();
    if (!key.startsWith("at_")) {
      return NextResponse.json({ ok: false, error: "API keys start with at_" }, { status: 400 });
    }
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/verify`, {
      method: "POST",
      headers: { "X-API-Key": key },
      cache: "no-store",
    });
    if (!res.ok) {
      return NextResponse.json(
        { ok: false, error: `backend rejected the key (HTTP ${res.status})` },
        { status: 401 },
      );
    }
    const info = await res.json();
    const store = await cookies();
    setSessionCookie(store, key, 60 * 60 * 8);
    return NextResponse.json({ ok: true, role: info.role, tenant: info.tenant_id });
  }

  // 2) user email + password (+ optional TOTP / recovery code) -> session token (ats_...)
  if (typeof body?.email === "string" && typeof body?.password === "string") {
    const loginBody: Record<string, string> = { email: body.email, password: body.password };
    if (typeof body.totp_code === "string" && body.totp_code.trim()) {
      loginBody.totp_code = body.totp_code.trim();
    }
    if (typeof body.recovery_code === "string" && body.recovery_code.trim()) {
      loginBody.recovery_code = body.recovery_code.trim();
    }
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(loginBody),
      cache: "no-store",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.session_token) {
      if (res.status === 401 && data.detail === "totp_required") {
        return NextResponse.json({ ok: false, error: "totp_required" }, { status: 401 });
      }
      const status = res.status === 429 ? 429 : res.status === 423 ? 423 : 401;
      const error = res.status === 429
        ? "too many sign-in attempts; try again shortly"
        : res.status === 423
          ? "account temporarily locked after repeated failed sign-ins; try again later"
          : res.status === 401 && typeof data.detail === "string" && data.detail.startsWith("invalid email")
            ? "invalid email or password"
            : "sign-in failed";
      return NextResponse.json({ ok: false, error }, { status });
    }
    const store = await cookies();
    setSessionCookie(store, data.session_token, 60 * 60 * 12);
    return NextResponse.json({
      ok: true,
      role: data.user?.role,
      tenant: data.tenant_id,
      auth_method: "password",
    });
  }

  return NextResponse.json(
    { ok: false, error: "provide an apiKey or email + password" },
    { status: 400 },
  );
}

export async function DELETE(req: Request) {
  if (!originAllowed(req)) return forbiddenOrigin();
  const store = await cookies();
  store.delete(KEY_COOKIE);
  return NextResponse.json({ ok: true });
}
