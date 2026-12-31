import test from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import { mkdtempSync, existsSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { CollectorClient } from "../index.js";

function event(n) {
  return {
    kind: "step.ended",
    execution_external_id: "run-1",
    event_id: `evt-${n}`,
    schema_version: "2",
    ts: new Date().toISOString(),
    payload: { seq: n, kind: "tool", target: "tool:x" },
  };
}

async function startServer(handler) {
  const requests = [];
  const server = http.createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    const parsed = body ? JSON.parse(body) : null;
    requests.push({ method: req.method, url: req.url, headers: req.headers, body: parsed });
    await handler(req, res, requests.length, parsed);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  return {
    url: `http://127.0.0.1:${port}`,
    requests,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}

function json(res, status, body = { ok: true }) {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
}

test("requires endpoint+apiKey or a sink", () => {
  assert.throws(() => new CollectorClient({}), /provide endpoint\+apiKey or an embedded sink/);
});

test("flush posts one batch with the API key header and clears the buffer", async () => {
  const srv = await startServer((req, res) => json(res, 200));
  try {
    const client = new CollectorClient({ endpoint: srv.url + "/", apiKey: "at_test_key", maxRetries: 1 });
    client.emit(event(1));
    client.emit(event(2));
    assert.equal(client.pending(), 2);
    const pending = await client.flush();
    assert.equal(pending, 0);
    assert.equal(srv.requests.length, 1);
    assert.equal(srv.requests[0].url, "/api/v1/events/batch");
    assert.equal(srv.requests[0].headers["x-api-key"], "at_test_key");
    assert.equal(srv.requests[0].body.events.length, 2);
    assert.equal(srv.requests[0].body.events[0].event_id, "evt-1");
  } finally {
    await srv.close();
  }
});

test("retries 5xx with backoff and succeeds", async () => {
  const srv = await startServer((req, res, n) => json(res, n < 3 ? 500 : 200));
  try {
    const client = new CollectorClient({
      endpoint: srv.url, apiKey: "at_k", maxRetries: 3, backoffBase: 1,
    });
    client.emit(event(1));
    await client.flush();
    assert.equal(srv.requests.length, 3);
    assert.equal(client.pending(), 0);
    assert.equal(client.lastError, null);
  } finally {
    await srv.close();
  }
});

test("permanent 4xx is not retried, warns, and drops the batch", async () => {
  const srv = await startServer((req, res) => json(res, 400, { detail: "bad" }));
  const warnings = [];
  const onWarning = (w) => warnings.push(String(w.message ?? w));
  process.on("warning", onWarning);
  try {
    const client = new CollectorClient({
      endpoint: srv.url, apiKey: "at_k", maxRetries: 4, backoffBase: 1, maxBuffer: 50,
    });
    client.emit(event(1));
    await client.flush();
    await new Promise((r) => setTimeout(r, 10));
    assert.equal(srv.requests.length, 1);
    assert.equal(client.pending(), 0);
    assert.ok(warnings.some((m) => m.includes("HTTP 400") && m.includes("not retried")), warnings.join("|"));
  } finally {
    process.off("warning", onWarning);
    await srv.close();
  }
});

test("exhausted retries requeue events and spool them; recovery resends and clears spool", async () => {
  let fail = true;
  const srv = await startServer((req, res) => json(res, fail ? 503 : 200));
  const dir = mkdtempSync(join(tmpdir(), "aegis-ts-"));
  const spool = join(dir, "spool.jsonl");
  try {
    const client = new CollectorClient({
      endpoint: srv.url, apiKey: "at_k", maxRetries: 2, backoffBase: 1, spoolPath: spool,
    });
    client.emit(event(1));
    client.emit(event(2));
    await client.flush();
    assert.equal(srv.requests.length, 2);
    assert.equal(client.pending(), 2); // reported from the spool while undelivered
    assert.ok(existsSync(spool));
    assert.equal(readFileSync(spool, "utf8").trim().split("\n").length, 2);
    assert.ok(client.lastError instanceof Error);

    fail = false;
    const before = srv.requests.length;
    await client.flush(); // the spool is drained on the next flush (no duplicate requeue)
    assert.equal(srv.requests.length, before + 1);
    assert.equal(srv.requests[before].body.events.length, 2);
    assert.equal(client.pending(), 0);
    assert.equal(existsSync(spool), false);
  } finally {
    await srv.close();
  }
});

test("sink mode delivers through the callback without HTTP", async () => {
  const batches = [];
  const client = new CollectorClient({ sink: (batch) => { batches.push(batch); } });
  client.emit(event(1));
  client.emit(event(2));
  await client.flush();
  assert.equal(batches.length, 1);
  assert.equal(batches[0].length, 2);
  assert.equal(client.pending(), 0);
  await client.flush(); // nothing buffered -> sink not called again
  assert.equal(batches.length, 1);
});

test("maxBuffer drops the oldest events", () => {
  const client = new CollectorClient({ sink: () => {}, maxBuffer: 3 });
  for (let i = 1; i <= 5; i += 1) client.emit(event(i));
  assert.equal(client.pending(), 3);
});
