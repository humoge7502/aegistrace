// Pattern example — requires `npm i langchain @langchain/core` (not executed in tests).
// Uses a LangChain.js callback handler to turn chains/tools/retrievers into AegisTrace
// steps without changing chain code: attach the handler per invocation.
import { CallbackHandler } from "@langchain/core/callbacks/base";
import * as aegistrace from "@aegistrace/sdk";

export class AegisTraceCallbackHandler extends CallbackHandler {
  name = "aegistrace_handler";

  constructor(ctx) {
    super();
    this.ctx = ctx;
    this.starts = new Map();
  }

  async handleChainStart(chain, inputs, runId) {
    this.starts.set(runId, performance.now());
    this.ctx.pinPrompt("user", JSON.stringify(inputs));
  }

  async handleChainEnd(outputs, runId) {
    const durationMs = performance.now() - (this.starts.get(runId) ?? performance.now());
    this.ctx.recordStep("custom", "langchain:chain", { durationMs });
    this.ctx.recordOutput(JSON.stringify(outputs));
  }

  async handleToolStart(tool, input, runId) {
    this.starts.set(runId, performance.now());
    this.ctx.recordStep("mcp", `langchain-tool:${tool.name ?? "tool"}`, {
      digest: aegistrace.hashContent(String(input)),
    });
  }

  async handleToolEnd(output, runId) {
    this.starts.set(runId, performance.now());
  }

  async handleChainError(err, runId) {
    this.ctx.recordError(err);
  }
}

export async function runChain(chain, question) {
  return aegistrace.withRun(async (ctx) => {
    const handler = new AegisTraceCallbackHandler(ctx);
    const result = await chain.invoke({ question }, { callbacks: [handler] });
    ctx.recordOutput(result);
    return result;
  }, { agentRef: "langchain-js-agent" });
}
