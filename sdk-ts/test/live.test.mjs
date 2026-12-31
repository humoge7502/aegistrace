// Live integration check against a running backend. Skipped unless both env vars are set:
//   AEGISTRACE_TS_LIVE_URL=http://127.0.0.1:8420
//   AEGISTRACE_TS_LIVE_KEY=at_...   (admin/operator/agent key with ingest rights)
import test from "node:test";
import assert from "node:assert/strict";

import * as at from "../index.js";

const URL = process.env.AEGISTRACE_TS_LIVE_URL;
const KEY = process.env.AEGISTRACE_TS_LIVE_KEY;

test("live: TS SDK execution is ingested and chains verify", { skip: !(URL && KEY) }, async () => {
  const client = at.init({ endpoint: URL, apiKey: KEY, agentRef: "ts-sdk-live", agentVersion: "0.7.0" });
  const runId = "ts-live-" + Date.now().toString(16);
  await at.withRun(async (ctx) => {
    ctx.pinPrompt("system", "live smoke prompt");
    await at.step(ctx, "retrieval", "kb://live", async (s) => {
      s.recordDocuments([{ id: "doc-live", text: "live document" }]);
    });
    await at.step(ctx, "mcp", "mcp://live", { digest: "sha256:" + "d".repeat(64) }, async () => "tool result");
    ctx.recordOutput("live output text");
  }, { runId, traceId: runId + "-trace" });
  assert.equal(client.pending(), 0);

  const headers = { "X-API-Key": KEY };
  const execs = await (await fetch(`${URL}/api/v1/executions?limit=200`, { headers })).json();
  const items = Array.isArray(execs) ? execs : (execs.items ?? []);
  const found = items.find((e) => (e.external_id ?? e.execution_external_id ?? e.id) === runId);
  assert.ok(found, `execution ${runId} not found in ${items.length} executions`);
  const detail = await (await fetch(`${URL}/api/v1/executions/${found.id}`, { headers })).json();
  assert.ok(JSON.stringify(detail).includes("ts-sdk-live") || JSON.stringify(detail).includes("retrieval"));

  const verify = await (await fetch(`${URL}/api/v1/evidence/chain/verify`, { headers })).json();
  assert.equal(verify.valid, true);
  assert.equal(verify.raw_events.valid, true);
});
