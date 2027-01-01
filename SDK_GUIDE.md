# AegisTrace Python SDK Guide (v0.9.0)

Package: `sdk/` → install with `pip install -e ./sdk` (add extras: `[openai]`,
`[anthropic]`, `[verify]`). Requires Python ≥ 3.11. Only runtime dependency: `httpx`.
Verification CLI needs `cryptography` (`pip install "aegistrace[verify]"`).

## 1. Initialise once

```python
import aegistrace

aegistrace.init(
    endpoint="http://127.0.0.1:8420",      # or use an embedded sink for tests/offline tools
    api_key="at_...",                       # agent-role key
    agent_ref="support-agent",
    agent_version="2.1.0",
    environment="production",               # selects the environment-aware baseline
    project="support-assistant",
    capture_content=False,                  # default: hashes only (privacy, ADR-005)
    sample_rate=1.0,                        # 0.0 disables emission; 0.1 keeps ~10% of runs
    max_retries=3, backoff_base=0.05,       # exponential backoff on transport failure
    spool_path=None,                        # optional JSONL spool for offline buffering
    background_flush=False,                 # optional background flusher thread
)
```

Alternative (tests/tools): `aegistrace.init(sink=callable)` — batches are delivered to
your function instead of HTTP. Events failing delivery are re-queued in a bounded buffer
(10k) and optionally spilled to `spool_path`; an unreported execution is `UNKNOWN` server-side.

## 2. Record an execution

```python
@aegistrace.trace                       # works on sync and async functions
def run_agent(question: str) -> str:
    aegistrace.pin_prompt("system", "You are a helpful agent.")   # hash-only
    with aegistrace.step("retrieval", "kb://policies") as s:
        docs = retrieve(question)
        s.record_documents(docs)        # reduced to (id, sha256)
    with aegistrace.step("mcp", "mcp://crm", digest=SERVER_DIGEST):
        ...
    return answer                       # @trace hashes it as the output
```

- `@trace` opens the execution, records the output digest, marks `completed`/`failed`
  (exception type + message hash are recorded; the raw message is never sent), and flushes.
- `aegistrace.step(kind, target, digest=None, version=None, meta=None)` is a sync **and**
  async context manager. Duration (`meta.duration_ms`) and exceptions (`error_type`,
  `error_hash`) are captured automatically.
- Kinds: `model`, `retrieval`, `tool`, `mcp`, `api`, `embedding`, `runtime`, `package`,
  `custom`.

## 3. Manual runs and context propagation

```python
ctx = aegistrace.start_run(agent_ref="batch-job", trace_id="trace-123")
ctx.record_step("model", "gpt-4o-mini")
ctx.record_output(result, output_kind="json")
ctx.finish("completed")
aegistrace.end_run()
```

Nested/agent-to-agent execution: `with aegistrace.child_run(agent_ref="sub-agent") as child:`
creates a linked execution sharing `trace_id` with `parent_execution_id` set, and restores
the parent context on exit. `current_run()` returns the active `RunContext` (also exposes
`run_id`, `trace_id`, `declare_dependency(source, target, relation=None)`, `record_error(exc)`).

## 4. Dependencies (blast-radius input)

```python
ctx.declare_dependency(
    {"kind": "tool", "name": "tool:send_email"},
    {"kind": "mcp_server", "name": "mcp://crm"},
    relation="invokes",
)
```
Emits `component.dependency`; the backend stores a declared `DEPENDS_ON` edge (confidence
0.8/hop) used by forward/reverse traversal and possible-exposure classification.

## 5. Provider & framework integrations

See `INTEGRATIONS.md`. Typical:

```python
from aegistrace.integrations import openai as at_openai
at_openai.instrument(client)            # OpenAI() or AsyncOpenAI()

from aegistrace.integrations import anthropic as at_anthropic
at_anthropic.instrument(client)

from aegistrace.integrations import mcp as at_mcp
at_mcp.instrument_session(session, "mcp://crm")
at_mcp.attest_server("mcp://crm", "1.0.0", digest)

from aegistrace.integrations import rag as at_rag
at_rag.record_retrieval("kb://policies", documents, embedding_model="text-embed-3-small")

from aegistrace.integrations import tools as at_tools
@at_tools.tool("send_email", digest=TOOL_DIGEST)
def send_email(to, body): ...
```

## 6. Privacy behaviour

- Content is hashed with canonical JSON (`sha256`, sorted keys, compact separators — matches
  backend hashing exactly). Raw documents/prompts/args never leave the process unless
  `capture_content=True` is set at init (and the backend must also allow content).
- `prompt.pinned` stores hash only; output is stored as digest; tool args are hashed.
- Every event carries `event_id` (idempotency key), `schema_version: "2"`, `ts` (UTC ISO).

## 7. Offline verification CLI

```bash
pip install "aegistrace[verify]"
aegistrace-verify certificate cert.json --public-key operator.pem --fingerprint sha256:...
aegistrace-verify bundle bundle.json --public-key operator.pem
aegistrace-verify dsse envelope.json --public-key operator.pem   # certificates, bundles, release manifests
# or: python -m aegistrace.verify bundle bundle.json
```
Exit codes: 0 valid, 1 invalid, 2 I/O error. Output is JSON with a `checks` map. Export a
bundle from `GET /api/v1/executions/{id}/evidence`; fetch public keys from
`/api/v1/keys/public` (unauthenticated) and store them out-of-band for stronger trust.

What verification proves: the bundle/certificate was signed by the holder of the key and
has not been modified; chain hashes inside the bundle recompute; certificate subject equals
the execution fingerprint. It does **not** prove a compromised client host told the truth.

## 8. Semver and compatibility

`aegistrace` follows semver (0.7.0) together with the TypeScript SDK `@aegistrace/sdk`. Event vocabulary is versioned (`schema_version`);
additive payload fields are backward compatible. Deprecated functions are kept for at least
one minor release with a docstring note.


## 9. TypeScript / Node SDK (`sdk-ts/`, `@aegistrace/sdk`)

A zero-dependency ESM SDK (Node ≥ 18, built-in `fetch`/`node:crypto`) that emits the same
schema-v2 event vocabulary as the Python SDK, for JS/TS agents (OpenAI Node, LangChain.js,
Vercel AI SDK, MCP tools):

```js
import * as aegistrace from "@aegistrace/sdk";
aegistrace.init({ endpoint: "http://127.0.0.1:8420", apiKey: "at_...", agentRef: "support-agent" });

const answer = await aegistrace.withRun(async (ctx) => {
  ctx.pinPrompt("system", systemPrompt);
  const docs = await aegistrace.step(ctx, "retrieval", "kb://policies", async (s) => {
    const found = await retrieve(question);
    s.recordDocuments(found);
    return found;
  });
  const reply = await aegistrace.step(ctx, "mcp", "mcp://crm", async () => callCrm());
  ctx.recordOutput(reply);
  return reply;
});
```

Mapping: `withRun`/`startRun` → `execution.started`; `step()`/`recordStep` → `step.ended`
(timed, `seq`, digest/meta, error type + hashed message); `recordDocuments` →
`component.observed`; `declareDependency` → `component.dependency`; `recordOutput` →
`output.produced`; `pinPrompt` → `prompt.pinned`; `finish`/`withRun` exit →
`execution.finished`; `childRun` → nested execution sharing `trace_id` with
`parent_execution_id`.

Delivery: events buffer and post as one batch on `flush()`/`finish()`/`close()`;
transport/429/5xx retry with exponential backoff; permanent 4xx drop with a warning;
exhausted retries go to a JSONL `spoolPath` (drained next flush) or back to memory.
`hashContent`/`canonicalJson`/`documentRefs` match the Python SDK for strings, integers,
booleans, null and objects built from them (floats in hashed objects are discouraged —
Python and JS format them differently). Raw content only with `captureContent: true`.

Tests: `cd sdk-ts && node --test test/` (19 unit + env-gated live test; see
`sdk-ts/README.md`). Examples under `sdk-ts/examples/` include a runnable quickstart and
provider adapter patterns (OpenAI Node, LangChain.js, Vercel AI SDK — illustrative and
not executed in CI because they need the provider packages).
