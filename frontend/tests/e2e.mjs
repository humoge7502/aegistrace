// Browser E2E smoke against a running console + API (Playwright/Chromium).
//
// Env:
//   E2E_BASE_URL  console origin (default http://127.0.0.1:3000)
//   E2E_API_URL   backend origin (default http://127.0.0.1:8420)
//   AEGISTRACE_KEY  bootstrap/admin API key (required)
//
// Verifies: login via session cookie, every console page renders with the real API,
// detection triage through the UI, and creating an investigation + note through the UI.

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

// 3. detection triage via the UI
await seedDetection();
await page.goto(`${BASE}/app/security`, { waitUntil: "domcontentloaded" });
const row = page.locator("li", { hasText: "AT-D002" }).first();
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
await page.locator("text=note from browser e2e").waitFor({ timeout: 15000 });
check("note added and listed", true);

check("no uncaught page errors", pageErrors.length === 0, pageErrors.join(" | "));

await browser.close();
if (failures > 0) {
  console.error(`E2E FAILED: ${failures} check(s)`);
  process.exit(1);
}
console.log("E2E PASSED");
