// Pattern example — requires `npm i ai @ai-sdk/openai` (not executed in tests).
// Wraps Vercel AI SDK generateText calls in a traced step and pins the prompt.
import { generateText } from "ai";
import { openai } from "@ai-sdk/openai";
import * as aegistrace from "@aegistrace/sdk";

aegistrace.init({
  endpoint: process.env.AEGISTRACE_ENDPOINT ?? "http://127.0.0.1:8420",
  apiKey: process.env.AEGISTRACE_API_KEY,
  agentRef: "vercel-ai-agent",
  agentVersion: "1.0.0",
});

export async function answer(question) {
  return aegistrace.withRun(async (ctx) => {
    ctx.pinPrompt("system", "You are helpful.");
    const { text } = await aegistrace.step(
      ctx, "model", "model:gpt-4o-mini",
      { version: "gpt-4o-mini" },
      async () => generateText({ model: openai("gpt-4o-mini"), prompt: question }),
    );
    ctx.recordOutput(text);
    return text;
  });
}
