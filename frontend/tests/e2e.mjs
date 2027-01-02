// Browser E2E smoke against a running console + API (Playwright/Chromium).
//
// Env:
//   E2E_BASE_URL  console origin (default http://127.0.0.1:3000)
//   E2E_API_URL   backend origin (default http://127.0.0.1:8420)
//   AEGISTRACE_KEY  bootstrap/admin API key (required)
//
// Verifies: login via session cookie, every console page renders with the real API,
// detection triage through the UI, and creating an investigation + note through the UI.

import crypto from "node:crypto";
import { chromium } from "playwright";

const BASE = process.env.E2E_BASE_URL ?? "http://127.0.0.1:3000";
const API = process.env.E2E_API_URL ?? "http://127.0.0.1:8420";
const KEY = process.env.AEGISTRACE_KEY;
if (!KEY) {
  console.error("E2E: AEGISTRACE_KEY is required (bootstrap/admin key of the test server)");
  process.exit(2);
}

let failures = 0;
function check(name, cond, extra = "") {
  if (cond) console.log(`ok   ${name}`);
  else {
    failures += 1;
    console.error(`FAIL ${name} ${extra}`);
  }
}

// Next.js hydrates client components after DOMContentLoaded; clicking a tab before
// hydration attaches is a no-op. Retry the tab click until the password form renders.
async function gotoLoginAndOpenPasswordTab(pg) {
  await pg.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
  await pg.waitForFunction(() => document.readyState === "complete", null, { timeout: 15000 });
  for (let i = 0; i < 30; i++) {
    if (await pg.locator("#email").count()) return;
    const tab = pg.locator('button[role="tab"]:has-text("Email")');
    if (await tab.count()) await tab.first().click({ timeout: 2000 }).catch(() => {});
    if (await pg.locator("#email").count()) return;
    await pg.waitForTimeout(250);
  }
  throw new Error("password tab did not render after hydration");
}

// Minimal TOTP (RFC 6238, 6 digits, 30s) so the browser flow can be exercised end-to-end.
function base32Decode(input) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = 0;
  let value = 0;
  const out = [];
  for (const ch of input.replace(/=+$/, "").toUpperCase()) {
    const idx = alphabet.indexOf(ch);
    if (idx < 0) throw new Error("invalid base32 secret");
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 255);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

function totpCode(secret) {
  const counter = Math.floor(Date.now() / 1000 / 30);
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64BE(BigInt(counter));
  const digest = crypto.createHmac("sha1", base32Decode(secret)).update(buf).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const code = ((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).toString().padStart(6, "0");
  return code;
}

async function seedDetection() {
  const ext = `e2e-${Date.now()}`;
  const digest = "sha256:" + "e".repeat(64);
  const res = await fetch(`${API}/api/v1/events/batch`, {
    method: "POST",
    headers: { "X-API-Key": KEY, "Content-Type": "application/json" },
    body: JSON.stringify({
      events: [
        { kind: "execution.started", execution_external_id: ext,
          payload: { agent_ref: "e2e-browser-agent", agent_version: "1.0.0" } },
        { kind: "step.ended", execution_external_id: ext,
          payload: { seq: 1, kind: "tool", target: "tool:delete_records", status: "ok", meta: {} } },
        { kind: "output.produced", execution_external_id: ext, payload: { digest } },
        { kind: "execution.finished", execution_external_id: ext, payload: { status: "completed" } },
      ],
    }),
  });
  if (!res.ok) throw new Error(`seed failed: HTTP ${res.status} ${await res.text()}`);
}

const browser = await chromium.launch();
const context = await browser.newContext();
const page = await context.newPage();
const pageErrors = [];
page.on("pageerror", (err) => pageErrors.push(String(err)));

// 1. login
await page.goto(`${BASE}/login`, { waitUntil: "domcontentloaded" });
await page.fill("#apiKey", KEY);
await page.click('button[type="submit"]');
await page.waitForURL((url) => url.pathname === "/app", { timeout: 20000 });
check("login redirects to /app", new URL(page.url()).pathname === "/app");

// 2. all console pages render with the real backend
const pages = [
  ["/app", "Trust overview"],
  ["/app/executions", "Executions"],
  ["/app/graph", "Causal Provenance Explorer"],
  ["/app/components", "Components"],
  ["/app/security", "Security Centre"],
  ["/app/investigations", "Investigations"],
  ["/app/policies", "Policy Centre"],
  ["/app/evidence", "Evidence Centre"],
  ["/app/reports", "Reports & inventory"],
  ["/app/integrations", "Integrations"],
  ["/app/certificates", "AI Trust Certificates"],
  ["/app/incidents", "Incidents"],
  ["/app/attackbench", "AttackBench"],
  ["/app/admin", "Administration"],
];
for (const [path, heading] of pages) {
  await page.goto(`${BASE}${path}`, { waitUntil: "domcontentloaded" });
  const h1 = (await page.locator("h1").first().textContent().catch(() => "")) ?? "";
  const body = await page.locator("body").innerText();
  check(`page ${path}`, h1.includes(heading) && !body.includes("Could not load"), `h1=${h1}`);
}

// 2b. execution detail page renders (regression guard: v0.10.0 audit — an onClick handler in
// the Server Component's tree made /app/executions/[id] throw whenever a hash was displayed)
{
  const exRes = await fetch(`${API}/api/v1/executions?limit=5`, { headers: { "X-API-Key": KEY } });
  const exList = await exRes.json().catch(() => []);
  const firstEx = Array.isArray(exList) ? exList.find((e) => e && e.id) : null;
  check("execution detail: seeded execution available", Boolean(firstEx?.id));
  if (firstEx?.id) {
    const resp = await page.goto(`${BASE}/app/executions/${firstEx.id}`, { waitUntil: "domcontentloaded" });
    const status = resp?.status() ?? 0;
    const body = await page.locator("body").innerText();
    const h1 = (await page.locator("h1").first().textContent().catch(() => "")) ?? "";
    const copyButtons = await page.locator('button[title$="(click to copy)"]').count();
    check(
      `execution detail ${firstEx.id} renders`,
      status === 200 && h1.includes(firstEx.external_id ?? "\u0000") && !body.includes("Could not load") && copyButtons > 0,
      `status=${status} h1=${h1} copyButtons=${copyButtons}`
    );
  }
}

// 3. detection triage via the UI
await seedDetection();
await page.goto(`${BASE}/app/security`, { waitUntil: "domcontentloaded" });
// In deployments with async ingestion (`AEGISTRACE_INGEST_ASYNC=true`) the batch is
// queued (202) and processed by a worker; poll briefly until the detection is visible.
let row = page.locator("li", { hasText: "AT-D002" }).first();
const deadline = Date.now() + 15000;
while (Date.now() < deadline) {
  if (await row.isVisible().catch(() => false)) break;
  await page.waitForTimeout(500);
  await page.reload({ waitUntil: "domcontentloaded" });
  row = page.locator("li", { hasText: "AT-D002" }).first();
}
await row.waitFor({ timeout: 15000 });
check("seeded detection visible in Security Centre", await row.isVisible());
await row.getByRole("button", { name: "false positive" }).click();
await page.waitForFunction(
  () => Array.from(document.querySelectorAll("li")).some(
    (li) => li.textContent.includes("AT-D002") && li.textContent.includes("false_positive")),
  null, { timeout: 15000 });
check("detection feedback persisted through proxy", true);

// 4. create an investigation + note through the UI
const title = `E2E case ${Date.now()}`;
await page.goto(`${BASE}/app/investigations`, { waitUntil: "domcontentloaded" });
await page.fill('input[placeholder="title (e.g. Suspected MCP server compromise)"]', title);
await page.click('button:has-text("Open case")');
await page.waitForURL(/\/app\/investigations\/[0-9a-f-]{36}$/, { timeout: 20000 });
const invH1 = (await page.locator("h1").textContent()) ?? "";
check("investigation detail opens with title", invH1.includes(title), invH1);
await page.fill('input[placeholder="add a note…"]', "note from browser e2e");
await page.click('button:has-text("Add")');
// the note legitimately appears twice: in the Notes list and as a refreshed timeline event
await page.locator("text=note from browser e2e").first().waitFor({ timeout: 15000 });
check("note added and listed", true);

check("no uncaught page errors", pageErrors.length === 0, pageErrors.join(" | "));

// 5. human identity: create a console user via the API, sign in with email + password,
//    then log out (session revoked server-side, cookie cleared, /app redirects to /login)
const userEmail = `e2e-user-${Date.now()}@example.test`;
const userPassword = "e2e-strong-password-123";
const createUser = await fetch(`${API}/api/v1/users`, {
  method: "POST",
  headers: { "X-API-Key": KEY, "Content-Type": "application/json" },
  body: JSON.stringify({ email: userEmail, name: "E2E User", role: "operator", password: userPassword }),
});
check("console user created via API", createUser.status === 200, `HTTP ${createUser.status}`);

const userCtx = await browser.newContext();
const userPage = await userCtx.newPage();
const userErrors = [];
userPage.on("pageerror", (err) => userErrors.push(String(err)));
await gotoLoginAndOpenPasswordTab(userPage);
await userPage.fill("#email", userEmail);
await userPage.fill("#password", userPassword);
await userPage.click('button[type="submit"]');
await userPage.waitForURL((url) => url.pathname === "/app", { timeout: 20000 });
check("password login redirects to /app", new URL(userPage.url()).pathname === "/app");
await userPage.goto(`${BASE}/app/investigations`, { waitUntil: "domcontentloaded" });
const invBody = await userPage.locator("body").innerText();
check("session user can browse the console", invBody.includes("Investigations") && !invBody.includes("Could not load"));

const logout = await userCtx.request.post(`${BASE}/api/logout`, { maxRedirects: 0 });
check("logout responds with redirect", logout.status() === 303, `HTTP ${logout.status()}`);
await userPage.goto(`${BASE}/app`, { waitUntil: "domcontentloaded" });
check("logged-out session is redirected to /login", new URL(userPage.url()).pathname === "/login");

// wrong password shows the generic error, not account details
await gotoLoginAndOpenPasswordTab(userPage);
await userPage.fill("#email", userEmail);
await userPage.fill("#password", "definitely-the-wrong-password");
await userPage.click('button[type="submit"]');
await userPage.locator("#login-error").waitFor({ timeout: 15000 });
const errText = await userPage.locator("#login-error").innerText();
check("wrong password shows generic error", errText.includes("invalid email or password"), errText);
check("no uncaught page errors (password user)", userErrors.length === 0, userErrors.join(" | "));
await userCtx.close();

// 6. TOTP MFA: enroll via the session API, then confirm the browser login prompts for the
//    code; finally an admin revokes that session through the console proxy (DELETE).
const mfaEmail = `e2e-mfa-${Date.now()}@example.test`;
const mfaPassword = "e2e-mfa-strong-password";
const createMfaUser = await fetch(`${API}/api/v1/users`, {
  method: "POST",
  headers: { "X-API-Key": KEY, "Content-Type": "application/json" },
  body: JSON.stringify({ email: mfaEmail, name: "MFA User", role: "operator", password: mfaPassword }),
});
check("MFA user created via API", createMfaUser.status === 200, `HTTP ${createMfaUser.status}`);
const mfaLogin = await fetch(`${API}/api/v1/auth/login`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ email: mfaEmail, password: mfaPassword }),
});
const mfaSessionToken = (await mfaLogin.json()).session_token;
const enrollRes = await fetch(`${API}/api/v1/auth/me/mfa/enroll`, {
  method: "POST",
  headers: { "X-API-Key": mfaSessionToken, "Content-Type": "application/json" },
  body: "{}",
});
const enrollBody = await enrollRes.json();
const mfaSecret = enrollBody.secret;
const activateRes = await fetch(`${API}/api/v1/auth/me/mfa/activate`, {
  method: "POST",
  headers: { "X-API-Key": mfaSessionToken, "Content-Type": "application/json" },
  body: JSON.stringify({ code: totpCode(mfaSecret) }),
});
check("MFA enrolled and activated via API", enrollRes.status === 200 && activateRes.status === 200,
  `enroll=${enrollRes.status} activate=${activateRes.status}`);

const mfaCtx = await browser.newContext();
const mfaPage = await mfaCtx.newPage();
const mfaErrors = [];
mfaPage.on("pageerror", (err) => mfaErrors.push(String(err)));
await gotoLoginAndOpenPasswordTab(mfaPage);
await mfaPage.fill("#email", mfaEmail);
await mfaPage.fill("#password", mfaPassword);
await mfaPage.click('button[type="submit"]');
await mfaPage.locator("#totp").waitFor({ timeout: 15000 });
check("MFA login prompts for authentication code", await mfaPage.locator("#totp").isVisible());
await mfaPage.fill("#totp", totpCode(mfaSecret));
await mfaPage.click('button[type="submit"]');
await mfaPage.waitForURL((url) => url.pathname === "/app", { timeout: 20000 });
check("TOTP code completes password login", new URL(mfaPage.url()).pathname === "/app");

const sessionList = await page.evaluate(async () => await (await fetch("/api/backend/auth/sessions")).json());
const mfaSession = Array.isArray(sessionList) ? sessionList.find((s) => s.email === mfaEmail) : null;
check("admin sees the MFA user's session via console proxy", Boolean(mfaSession));
let deleteStatus = 0;
if (mfaSession) {
  deleteStatus = await page.evaluate(async (id) => {
    const res = await fetch(`/api/backend/auth/sessions/${id}`, { method: "DELETE" });
    return res.status;
  }, mfaSession.id);
}
check("session revoke through console proxy (DELETE) works", deleteStatus === 200, `HTTP ${deleteStatus}`);
const afterRevoke = await mfaPage.evaluate(async () => (await fetch("/api/backend/auth/me")).status);
check("revoked session is rejected by the backend", afterRevoke === 401, `HTTP ${afterRevoke}`);
check("no uncaught page errors (MFA user)", mfaErrors.length === 0, mfaErrors.join(" | "));
await mfaCtx.close();

await browser.close();
if (failures > 0) {
  console.error(`E2E FAILED: ${failures} check(s)`);
  process.exit(1);
}
console.log("E2E PASSED");
