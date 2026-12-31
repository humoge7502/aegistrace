/**
 * Same-origin check for state-changing console API routes (defence in depth on top
 * of the SameSite=Lax session cookie). Browsers send an Origin header on cross-site
 * and same-origin POST/PUT/PATCH/DELETE; non-browser clients (CLI, server-to-server)
 * send none and are allowed. A mismatching Origin is rejected.
 */
export function originAllowed(req: Request): boolean {
  if (req.method === "GET" || req.method === "HEAD" || req.method === "OPTIONS") return true;
  const origin = req.headers.get("origin");
  if (!origin) return true;
  try {
    const originHost = new URL(origin).host;
    const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host");
    return Boolean(host) && originHost === host;
  } catch {
    return false;
  }
}

export function forbiddenOrigin(): Response {
  return new Response(JSON.stringify({ error: "cross-origin request rejected" }), {
    status: 403,
    headers: { "Content-Type": "application/json" },
  });
}
