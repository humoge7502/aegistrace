# AegisTrace Integrations (v0.9.0)

All integrations are thin wrappers around the **real** client surfaces documented by each
provider; they record a step (model/tool/retrieval) with hashed prompts/args and, where
available, token usage metadata. None of them calls the provider itself.

**Verification status:** every integration is **stub-verified by automated tests**
(`backend/tests/test_sdk.py`, `backend/tests/test_sdk_v2.py`) against fake clients that
match the documented call shape. **Live-provider calls are UNVERIFIED** in this repository
because no provider credentials exist in the build environment. Do not claim live
verification until you run them with real credentials.

| Provider / framework | Module | Instrument call | Step recorded |
|---|---|---|---|
| OpenAI (sync + async) | `integrations.openai` | `at_openai.instrument(client)` | `model` → `openai/<model>` |
| Azure OpenAI | `integrations.azure_openai` | `at_azure.instrument(client, deployment=...)` | `model` → `azure/<model>` |
| Anthropic (sync + async) | `integrations.anthropic` | `at_anthropic.instrument(client)` | `model` → `anthropic/<model>` + system prompt hash |
| Google Gemini / GenAI | `integrations.gemini` | `at_gemini.instrument(model)` or `instrument_client(client)` | `model` → `google/<model>` |
| AWS Bedrock (boto3) | `integrations.bedrock` | `at_bedrock.instrument(client)` | `model` → `bedrock/<modelId>` |
| Hugging Face InferenceClient | `integrations.huggingface` | `at_hf.instrument(client)` | `model` → `hf/<model>` |
| LiteLLM | `integrations.litellm` | `at_litellm.instrument(litellm_module)` | `model` → `litellm/<model>` |
| LangChain callbacks | `integrations.langchain` | `AegisTraceCallbackHandler()` pass in `callbacks=[...]` | `model`, `tool`, `retrieval` |
| LlamaIndex callbacks | `integrations.llama_index` | `AegisTraceLlamaIndexHandler()` add to callback manager | `model`, `tool`, `retrieval` |
| MCP client sessions | `integrations.mcp` | `instrument_session(session, "mcp://server")`; `attest_server(...)`; `attest_tool(...)` | `mcp` step with tool name + args hash; server digest |
| RAG / vector retrieval | `integrations.rag` | `record_retrieval(index_id, documents, embedding_model=...)` | `retrieval` step with `(id, hash)` doc refs |
| Local tools/functions | `integrations.tools` | `@at_tools.tool("name", digest=...)` | `tool` step with args hash |

## Example: OpenAI

```python
from openai import OpenAI
from aegistrace.integrations import openai as at_openai
import aegistrace

aegistrace.init(endpoint="http://127.0.0.1:8420", api_key="at_...", agent_ref="support-agent")
client = OpenAI()
at_openai.instrument(client)

@aegistrace.trace
def run(question: str):
    aegistrace.pin_prompt("system", SYSTEM_PROMPT)
    return client.chat.completions.create(model="gpt-4o-mini",
                                          messages=[{"role": "user", "content": question}])
```
Async clients (`AsyncOpenAI`, `AsyncAnthropic`, `google.genai` async, `acompletion`) are
detected via `inspect.iscoroutinefunction` and wrapped with an async wrapper.

## Example: LangChain

```python
from aegistrace.integrations.langchain import AegisTraceCallbackHandler
handler = AegisTraceCallbackHandler()
result = chain.invoke({"question": q}, config={"callbacks": [handler]})
```

## Streaming and retries

Streaming calls (`stream=True`) are recorded at invocation time with `meta.stream=true`;
token usage is unavailable in that path. If a provider call raises, the `@trace` wrapper
records the failure (exception type + message hash) and the execution finishes `failed`.
Provider retries happen outside AegisTrace and therefore appear as one recorded step unless
the SDK wrapper is called per attempt.

## Baseline registration for integrations

Register a matching baseline so expected-vs-observed comparisons work:

- `steps[].target` must equal the recorded target (e.g. `openai/gpt-4o-mini`).
- `component_digests` pin the digest you pass to `attest_server`/`attest_tool`/step
  `digest=` (for model artifacts, tool builds, MCP builds).
- `prompt_hashes` should use `aegistrace.redaction.hash_content` (canonical, matches backend).
- `allowed_destinations` (optional) constrains outbound tool/MCP calls whose metadata
  reports a `destination`/`recipient`/`url` — used by the exfiltration-indicator rule.

## TypeScript / Node SDK (`sdk-ts/`)

`@aegistrace/sdk` ships in-repo (zero dependencies, ESM, Node ≥ 18) and mirrors the
Python SDK's event vocabulary. Instrument a JS/TS agent with `withRun` + `step` (or
the `trace` wrapper) and it is verified by the same backend. `sdk-ts/test/` has 19 unit
tests plus a live integration test run against a real backend (20/20 locally at
v0.7.0); a live step is wired into the `e2e` CI job.

Pattern examples in `sdk-ts/examples/` (not executed in tests — they need the provider
packages):
- `openai-node.mjs` — wraps `client.chat.completions.create` in a `model` step with a
  pinned system prompt and hashed output.
- `langchain-js.mjs` — a LangChain.js `CallbackHandler` subclass mapping chain/tool
  events to steps (attach per invocation).
- `vercel-ai.mjs` — wraps `generateText` in a traced `model` step.
- `quickstart.mjs` — runnable with the embedded sink (no server needed).

## What is NOT integrated (honest gaps)

- No live provider smoke tests have been executed in this repo (no credentials). An
  environment-gated suite (`backend/tests/test_live_providers.py`) exists: it exercises
  OpenAI / Anthropic / Gemini when `AEGISTRACE_LIVE_OPENAI_KEY`, `AEGISTRACE_LIVE_ANTHROPIC_KEY`
  or `AEGISTRACE_LIVE_GEMINI_KEY` are set and skips cleanly otherwise (`pytest -q -rs`).
- SDK wrappers now record **failed** model/tool calls as observed steps (`error_type` +
  SHA-256 of the message, `failed: true`; message never stored) and re-raise the original
  exception unchanged (`sdk/aegistrace/integrations/_failures.py`).
- The TypeScript SDK's provider examples are patterns only (not run against provider
  SDKs); the TS SDK core itself is verified against a live local backend.
- OpenAI Realtime / Assistants API, Bedrock `converse_stream` full event stream, and
  LangGraph state-level tracing are not instrumented; wrap the underlying client or use
  explicit `aegistrace.step(...)` calls.
- MCP server-side accounting (as opposed to client-side session wrapping) is not provided.
- Host-level runtime collection (eBPF/syscall) is future work (see `SECURITY_ROADMAP.md`).
