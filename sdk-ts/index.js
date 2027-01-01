/**
 * AegisTrace TypeScript/Node SDK — minimal-change instrumentation for AI agents.
 *
 *   import * as aegistrace from "@aegistrace/sdk";
 *   aegistrace.init({ endpoint: "http://127.0.0.1:8420", apiKey: "at_..." });
 *
 *   const answer = await aegistrace.withRun(async (ctx) => {
 *     ctx.pinPrompt("system", systemPrompt);
 *     const docs = await aegistrace.step(ctx, "retrieval", "kb://policies", async (s) => {
 *       const found = await retrieve(question);
 *       s.recordDocuments(found);
 *       return found;
 *     });
 *     const reply = await aegistrace.step(ctx, "mcp", "mcp://crm", async () => callCrm());
 *     ctx.recordOutput(reply);
 *     return reply;
 *   }, { agentRef: "support-agent", agentVersion: "1.4.0" });
 *
 * Privacy: content is hashed (SHA-256) by default; nothing raw leaves the process
 * unless captureContent: true is passed explicitly (ADR-005).
 */
export { CollectorClient } from "./src/client.js";
export {
  RunContext,
  childRun,
  currentRun,
  endRun,
  getClient,
  init,
  pinPrompt,
  startRun,
  step,
  trace,
  withRun,
} from "./src/run.js";
export { canonicalJson, documentRefs, hashContent, sha256Hex } from "./src/redaction.js";

export const VERSION = "0.10.1";
