import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { BACKEND_URL, KEY_COOKIE } from "@/lib/api";

function loginError(req: Request, message: string) {
  const url = new URL("/login", req.url);
  url.searchParams.set("error", message);
  return NextResponse.redirect(url);
}

export async function GET(req: Request) {
  const url = new URL(req.url);
  const idpError = url.searchParams.get("error");
  if (idpError) {
    return loginError(req, `identity provider returned: ${idpError}`);
  }
  const code = url.searchParams.get("code");
  const state = url.searchParams.get("state");
  if (!code || !state) {
    return loginError(req, "SSO callback missing code/state");
  }
  try {
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/oidc/callback`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, state }),
      cache: "no-store",
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || typeof body.session_token !== "string") {
      const detail = typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`;
      return loginError(req, `SSO sign-in failed: ${detail}`);
    }
    const store = await cookies();
    store.set(KEY_COOKIE, body.session_token, {
      httpOnly: true,
      sameSite: "lax",
      path: "/",
      maxAge: 60 * 60 * 12,
      secure: process.env.NODE_ENV === "production",
    });
    return NextResponse.redirect(new URL("/app", req.url));
  } catch {
    return loginError(req, "SSO sign-in failed: backend unreachable");
  }
}
