# AegisTrace Python SDK Guide (v0.2.0)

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

`aegistrace` follows semver (0.2.0). Event vocabulary is versioned (`schema_version`);
additive payload fields are backward compatible. Deprecated functions are kept for at least
one minor release with a docstring note.
