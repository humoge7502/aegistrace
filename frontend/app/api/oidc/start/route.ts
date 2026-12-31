import { NextResponse } from "next/server";

import { BACKEND_URL } from "@/lib/api";

function loginError(req: Request, message: string) {
  const url = new URL("/login", req.url);
  url.searchParams.set("error", message);
  return NextResponse.redirect(url);
}

export async function GET(req: Request) {
  try {
    const res = await fetch(`${BACKEND_URL}/api/v1/auth/oidc/start`, { cache: "no-store" });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || typeof body.authorization_url !== "string") {
      const detail = typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`;
      return loginError(req, `SSO unavailable: ${detail}`);
    }
    return NextResponse.redirect(body.authorization_url);
  } catch {
    return loginError(req, "SSO unavailable: backend unreachable");
  }
}
