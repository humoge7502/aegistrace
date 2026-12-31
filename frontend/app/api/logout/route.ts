import { NextResponse } from "next/server";
import { cookies } from "next/headers";

import { BACKEND_URL, KEY_COOKIE } from "@/lib/api";
import { forbiddenOrigin, originAllowed } from "@/lib/origin";

export async function POST(req: Request) {
  if (!originAllowed(req)) return forbiddenOrigin();
  const store = await cookies();
  const key = store.get(KEY_COOKIE)?.value;
  // revoke server-side session tokens (user logins); API keys are unaffected
  if (key && key.startsWith("ats_")) {
    try {
      await fetch(`${BACKEND_URL}/api/v1/auth/logout`, {
        method: "POST",
        headers: { "X-API-Key": key },
        cache: "no-store",
      });
    } catch {
      /* best effort — the cookie is cleared regardless */
    }
  }
  store.delete(KEY_COOKIE);
  return NextResponse.redirect(new URL("/login", req.url), { status: 303 });
}
