import test from "node:test";
import assert from "node:assert/strict";

import * as at from "../index.js";

function collector() {
  const batches = [];
  const client = at.init({ sink: (batch) => { batches.push(batch); }, agentRef: "default-agent" });
  const events = () => batches.flat();
  return { batches, events, client };
}

test("withRun emits started → steps → output → prompt → finished (schema v2)", async () => {
  const { events } = collector();
  const result = await at.withRun(async (ctx) => {
    const p = ctx.pinPrompt("system", "you are helpful");
    assert.match(p, /^sha256:[0-9a-f]{64}$/);
    ctx.recordStep("tool", "tool:search", {
      digest: "sha256:" + "a".repeat(64), meta: { note: "x" }, version: "2.1", durationMs: 12.3456,
    });
    const digest = ctx.recordOutput({ answer: 42 });
    assert.match(digest, /^sha256:[0-9a-f]{64}$/);
    return "done";
  }, { agentRef: "ts-agent", agentVersion: "1.2.3", runId: "run-fixed", traceId: "trace-fixed" });

  assert.equal(result, "done");
  const evs = events();
  assert.deepEqual(evs.map((e) => e.kind), [
    "execution.started", "prompt.pinned", "step.ended", "output.produced", "execution.finished",
  ]);
  for (const e of evs) {
    assert.equal(e.schema_version, "2");
    assert.match(e.event_id, /^[0-9a-f]{32}$/);
    assert.ok(!Number.isNaN(Date.parse(e.ts)));
    assert.equal(e.execution_external_id, "run-fixed");
  }
  assert.equal(new Set(evs.map((e) => e.event_id)).size, evs.length);
  const started = evs[0].payload;
  assert.equal(started.agent_ref, "ts-agent");
  assert.equal(started.agent_version, "1.2.3");
  assert.equal(started.trace_id, "trace-fixed");
  const step = evs[2].payload;
  assert.equal(step.seq, 1);
  assert.equal(step.kind, "tool");
  assert.equal(step.digest, "sha256:" + "a".repeat(64));
  assert.equal(step.version, "2.1");
  assert.equal(step.meta.duration_ms, 12.346); // rounded to 3 decimals like the Python SDK
  assert.equal(evs[3].payload.output_kind, "text");
  assert.equal(evs[4].payload.status, "completed");
  assert.equal(evs[3].payload.content, undefined, "content must not be captured by default");
});

test("withRun records failures: exception step + status failed + rethrow", async () => {
  const { events } = collector();
  await assert.rejects(
    at.withRun(async (ctx) => {
      ctx.recordStep("tool", "tool:explode");
      throw new TypeError("boom secret text");
    }, { agentRef: "ts-agent" }),
    /boom secret text/,
  );
  const evs = events();
  const kinds = evs.map((e) => e.kind);
  assert.deepEqual(kinds.slice(-2), ["step.ended", "execution.finished"]);
  const errStep = evs[evs.length - 2].payload;
  assert.equal(errStep.kind, "custom");
  assert.equal(errStep.target, "exception:TypeError");
  assert.equal(errStep.meta.error_type, "TypeError");
  assert.equal(errStep.meta.error_hash, at.hashContent("boom secret text"));
  assert.ok(!JSON.stringify(evs).includes("boom secret text"), "error message must be hashed, not leaked");
  assert.equal(evs[evs.length - 1].payload.status, "failed");
});

test("step() times work, records documents and error metadata, returns value", async () => {
  const { events } = collector();
  let result;
  await at.withRun(async (ctx) => {
    result = await at.step(ctx, "retrieval", "kb://policies", { digest: "sha256:" + "b".repeat(64) },
      async (s) => {
        s.recordDocuments([{ id: "d1", text: "hello" }, "plain doc"]);
        await new Promise((r) => setTimeout(r, 5));
        return 42;
      });
    assert.equal(await at.step(ctx, "assistant", "llm:mock", async () => "ok"), "ok");
    await assert.rejects(
      at.step(ctx, "tool", "tool:fail", async () => { throw new RangeError("bad range"); }),
      /bad range/,
    );
  }, { agentRef: "ts-agent" });
  assert.equal(result, 42);
  const steps = events().filter((e) => e.kind === "step.ended").map((e) => e.payload);
  assert.equal(steps.length, 3);
  assert.equal(steps[0].kind, "retrieval");
  assert.equal(steps[0].digest, "sha256:" + "b".repeat(64));
  assert.deepEqual(steps[0].meta.documents, [
    { id: "d1", hash: at.hashContent("hello") },
    { id: "doc-1", hash: at.hashContent("plain doc") },
  ]);
  assert.ok(steps[0].meta.duration_ms >= 4);
  assert.equal(steps[1].seq, 2);
  assert.equal(steps[2].meta.error_type, "RangeError");
  assert.equal(steps[2].meta.error_hash, at.hashContent("bad range"));
});

test("childRun links parent_execution_id and shares trace_id; restores current run", async () => {
  const { events } = collector();
  await at.withRun(async (parent) => {
    await at.childRun(async (child) => {
      assert.equal(at.currentRun(), child);
      child.recordStep("tool", "tool:sub");
    }, { agentRef: "sub-agent" });
    assert.equal(at.currentRun(), parent);
  }, { agentRef: "ts-agent", runId: "parent-run", traceId: "trace-1" });

  const started = events().filter((e) => e.kind === "execution.started").map((e) => e.payload);
  assert.equal(started.length, 2);
  assert.equal(started[0].trace_id, "trace-1");
  assert.equal(started[1].trace_id, "trace-1");
  assert.equal(started[1].parent_execution_id, "parent-run");
  assert.equal(started[1].agent_ref, "sub-agent");
});

test("captureContent and sampling options", async () => {
  const captured = [];
  at.init({ sink: (batch) => { captured.push(...batch); }, captureContent: true });
  await at.withRun(async (ctx) => { ctx.recordOutput("raw output text"); });
  const outputEvent = captured.find((e) => e.kind === "output.produced");
  assert.equal(outputEvent.payload.content, "raw output text");

  at.init({ sink: () => {}, sampleRate: 0 });
  const ctx = at.startRun({ agentRef: "sampled-out" });
  assert.equal(ctx.sampled, false);
  ctx.recordStep("tool", "tool:x");
  await ctx.finish();
  assert.equal(ctx.finished, true);
  at.endRun(); // leave no current run behind for later tests
});

test("trace() wraps a function and records success and failure", async () => {
  const { events } = collector();
  const ok = at.trace(async (ctx, a, b) => {
    ctx.recordStep("tool", "tool:add");
    return a + b;
  }, { agentRef: "ts-agent" });
  assert.equal(await ok(2, 3), 5);

  const bad = at.trace(async () => { throw new Error("nope"); }, { agentRef: "ts-agent" });
  await assert.rejects(bad(), /nope/);
  const finished = events().filter((e) => e.kind === "execution.finished").map((e) => e.payload.status);
  assert.deepEqual(finished, ["completed", "failed"]);
});

test("pinPrompt global helper uses the current run; returns null outside a run", async () => {
  const batches = [];
  at.init({ sink: (batch) => { batches.push(...batch); } });
  at.endRun();
  assert.equal(at.pinPrompt("user", "x"), null);
  const ctx = at.startRun({ agentRef: "ts-agent" });
  const digest = at.pinPrompt("user", "hello prompt");
  assert.equal(digest, at.hashContent("hello prompt"));
  await ctx.finish(); // flushes buffered events to the sink
  const pinned = batches.find((e) => e.kind === "prompt.pinned");
  assert.equal(pinned.payload.hash, digest);
  assert.equal(pinned.payload.role, "user");
  at.endRun();
  assert.equal(at.currentRun(), null);
});

test("recordDocuments and declareDependency emit component events", async () => {
  const { events } = collector();
  await at.withRun(async (ctx) => {
    ctx.recordDocuments([{ id: "d1", hash: "sha256:" + "c".repeat(64) }]);
    ctx.declareDependency(
      { kind: "agent", name: "support-agent" },
      { kind: "mcp_server", name: "mcp://crm", version: "1.0" },
      "uses",
    );
  }, { agentRef: "ts-agent" });
  const evs = events();
  const observed = evs.find((e) => e.kind === "component.observed").payload;
  assert.equal(observed.kind, "document");
  assert.equal(observed.meta.documents[0].id, "d1");
  const dep = evs.find((e) => e.kind === "component.dependency").payload;
  assert.equal(dep.relation, "uses");
  assert.equal(dep.target.kind, "mcp_server");
});
