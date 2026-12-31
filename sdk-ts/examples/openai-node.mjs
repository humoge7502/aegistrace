// Pattern example — requires `npm i openai` (not executed in this repo's tests).
// Wraps the OpenAI Node SDK so each chat completion is a traced step with a pinned
// prompt and hashed output; model/version/digest go into the step so AegisTrace can
// compare observed execution against the registered baseline.
import OpenAI from "openai";
import * as aegistrace from "@aegistrace/sdk";

const client = new OpenAI(); // OPENAI_API_KEY from env
aegistrace.init({
  endpoint: process.env.AEGISTRACE_ENDPOINT ?? "http://127.0.0.1:8420",
  apiKey: process.env.AEGISTRACE_API_KEY,
  agentRef: "openai-node-agent",
  agentVersion: "1.0.0",
});

export async function answer(question) {
  return aegistrace.withRun(async (ctx) => {
    ctx.pinPrompt("system", process.env.SYSTEM_PROMPT ?? "You are helpful.");
    const completion = await aegistrace.step(
      ctx, "model", "model:gpt-4o-mini",
      { version: "gpt-4o-mini" },
      async () => client.chat.completions.create({
        model: "gpt-4o-mini",
        messages: [{ role: "user", content: question }],
      }),
    );
    const text = completion.choices[0]?.message?.content ?? "";
    ctx.recordOutput(text);
    return text;
  }, { traceId: crypto.randomUUID() });
}
