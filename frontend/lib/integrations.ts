export type Integration = {
  name: string;
  module: string;
  records: string;
  status: "stub-verified" | "live unverified";
};

// Mirrors INTEGRATIONS.md. Verification status is deliberately honest:
// every adapter is exercised by automated tests against fake clients that match
// the documented call shape; live-provider calls have NOT been executed in CI.
export const INTEGRATIONS: Integration[] = [
  { name: "OpenAI (sync + async)", module: "aegistrace.integrations.openai", records: "model step, prompt hash, token usage", status: "stub-verified" },
  { name: "Anthropic (sync + async)", module: "aegistrace.integrations.anthropic", records: "model step, system prompt hash", status: "stub-verified" },
  { name: "Google Gemini", module: "aegistrace.integrations.gemini", records: "model step (model + client wrapping)", status: "stub-verified" },
  { name: "Azure OpenAI", module: "aegistrace.integrations.azure_openai", records: "model step (deployment target)", status: "stub-verified" },
  { name: "AWS Bedrock", module: "aegistrace.integrations.bedrock", records: "model step via boto3 client", status: "stub-verified" },
  { name: "Hugging Face", module: "aegistrace.integrations.huggingface", records: "model step (chat + text generation)", status: "stub-verified" },
  { name: "LiteLLM", module: "aegistrace.integrations.litellm", records: "model step (completion/acompletion)", status: "stub-verified" },
  { name: "LangChain", module: "aegistrace.integrations.langchain", records: "model / tool / retrieval via callback handler", status: "stub-verified" },
  { name: "LlamaIndex", module: "aegistrace.integrations.llama_index", records: "model / tool / retrieval via callback handler", status: "stub-verified" },
  { name: "MCP sessions", module: "aegistrace.integrations.mcp", records: "mcp step, tool args hash, server attestation", status: "stub-verified" },
  { name: "RAG / retrieval", module: "aegistrace.integrations.rag", records: "retrieval step with (id, hash) doc refs", status: "stub-verified" },
  { name: "Local tools", module: "aegistrace.integrations.tools", records: "tool step, args hash, optional digest", status: "stub-verified" },
  { name: "TypeScript / Node SDK", module: "sdk-ts (@aegistrace/sdk) + examples for OpenAI Node, LangChain.js, Vercel AI", records: "schema v2 events: steps, prompt hashes, doc refs, output digests, child runs", status: "stub-verified" },
];
