# @aegistrace/sdk — TypeScript / Node SDK

Zero-dependency ESM SDK (Node ≥ 18, uses built-in `fetch`/`node:crypto`) for emitting
hash-by-default execution evidence to AegisTrace. Mirrors the Python SDK's event
vocabulary and collector semantics so JS/TS agents (OpenAI Node, LangChain.js, Vercel AI
SDK, MCP tools) can be verified by the same backend.

```js
import * as aegistrace from "@aegistrace/sdk"; // or "../sdk-ts/index.js" from this repo

aegistrace.init({
  endpoint: "http://127.0.0.1:8420",
  apiKey: "at_...",            // agent/operator key with ingest rights
  agentRef: "support-agent",
  agentVersion: "1.4.0",
  // captureContent: true,     // opt-in only: raw content otherwise never leaves the process
  // spoolPath: "./aegis-spool.jsonl",  // persist undelivered events across restarts
});

const answer = await aegistrace.withRun(async (ctx) => {
  ctx.pinPrompt("system", systemPrompt);                       // hashed, stored as prompt hash

  const docs = await aegistrace.step(ctx, "retrieval", "kb://policies", async (s) => {
    const found = await retrieve(question);
    s.recordDocuments(found);                                  // id + hash of each document
    return found;
  });

  const reply = await aegistrace.step(ctx, "mcp", "mcp://crm", { digest: "sha256:..." },
    async () => callTool("lookup_customer", { id }));

  ctx.recordOutput(reply);                                     // output digest (content only if opted in)
  return reply;
}, { traceId: "req-123" });

await aegistrace.getClient().close();
```

## What gets emitted (schema_version "2")

| Call | Event kind | Notes |
|---|---|---|
| `withRun` / `startRun` | `execution.started` | `agent_ref`, `agent_version`, `trace_id`, optional `environment`, `project`, `rerun_of`, `parent_execution_id` |
| `step(ctx, kind, target, …)` / `ctx.recordStep` | `step.ended` | `seq` (1-based), `kind`, `target`, optional `digest`/`version`/`meta`; `duration_ms` measured by `step()`; errors become `meta.error_type` + `error_hash` (message never sent) |
| `s.recordDocuments(docs)` | `component.observed` (kind `document`) | `[{id, hash}]` |
| `ctx.declareDependency(src, tgt, rel)` | `component.dependency` | feeds blast-radius analysis |
| `ctx.recordOutput(out)` | `output.produced` | `digest`, `output_kind`, optional `output_id` |
| `ctx.pinPrompt(role, content)` | `prompt.pinned` | `{role, hash}` |
| `ctx.finish(status)` / `withRun` exit | `execution.finished` | `completed` / `failed`; flushes the client |
| `ctx.recordError(err)` | `step.ended` (kind `custom`) | `exception:<Type>` with hashed message |
| `childRun(fn, opts)` | own execution | shares parent `trace_id`, sets `parent_execution_id` (agent-to-agent chains) |

Every event carries `event_id` (idempotency key), `schema_version: "2"`, `ts` (ISO-8601).

## Delivery semantics

- Events buffer in memory and are posted as one batch (`POST /api/v1/events/batch`) on
  `flush()` / `finish()` / `close()`. Buffer is bounded (`maxBuffer`, default 10 000);
  oldest events are dropped first.
- Retries: transport errors, 429 and 5xx retry up to `maxRetries` (default 3) with
  exponential backoff from `backoffBase` ms (default 50).
- Permanent 4xx (400/401/403/404/422) are **not** retried; a warning is emitted and the
  batch is dropped so a bad payload cannot poison the spool.
- After exhausted retries: with `spoolPath`, events are written to a JSONL spool and
  drained on the next flush; without it they are requeued in memory. `pending()` reports
  buffer + spool.
- `sink` mode (a function receiving batches) is for tests and offline tools — no HTTP.

## Privacy

Content is hashed (SHA-256) by default (`hashContent` matches the Python SDK and backend
`canonical_json` for strings, integers, booleans, null and objects built from them).
Raw content is only included in `output.produced` when `captureContent: true`. Error
messages are hashed, never sent verbatim.

## Testing

```bash
cd sdk-ts && node --test test/          # 19 unit tests + 1 live test (skipped by default)
# live integration against a running backend:
AEGISTRACE_TS_LIVE_URL=http://127.0.0.1:8420 AEGISTRACE_TS_LIVE_KEY=at_... node --test test/
```

Verified locally at v0.7.0: 19/19 unit tests, live test green against a fresh backend
(execution ingested, chains verify). The `examples/` folder has a runnable quickstart and
adapter patterns for OpenAI Node, LangChain.js and the Vercel AI SDK (patterns are
illustrative and are not executed in CI because they need the provider packages).
