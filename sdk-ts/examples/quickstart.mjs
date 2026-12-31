// Runnable quickstart: uses the embedded sink so it needs no server.
// Run: node examples/quickstart.mjs
import * as aegistrace from "../index.js";

const collected = [];
aegistrace.init({
  sink: (batch) => { collected.push(...batch); },
  agentRef: "quickstart-agent",
  agentVersion: "1.0.0",
});

await aegistrace.withRun(async (ctx) => {
  ctx.pinPrompt("system", "You are a careful support agent.");
  const docs = await aegistrace.step(ctx, "retrieval", "kb://policies", async (s) => {
    const found = [{ id: "doc-1", text: "Refunds are processed within 5 business days." }];
    s.recordDocuments(found);
    return found;
  });
  const answer = await aegistrace.step(ctx, "mcp", "mcp://crm", async () => {
    return `Answer grounded in ${docs.length} document(s)`;
  });
  ctx.recordOutput(answer);
  ctx.declareDependency(
    { kind: "agent", name: "quickstart-agent" },
    { kind: "mcp_server", name: "mcp://crm" },
    "uses",
  );
}, { environment: "local" });

console.log(JSON.stringify(collected.map((e) => ({ kind: e.kind, payload: e.payload })), null, 2));
