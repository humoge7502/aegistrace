# AegisTrace examples

Six runnable examples. Every one uses an **embedded sink** by default, so no server or
API key is needed — they print a summary of the provenance events the SDK produced.
Set `AEGISTRACE_EXTERNAL=1` together with `AEGISTRACE_ENDPOINT` and `AEGISTRACE_API_KEY`
to send the same events to a running AegisTrace backend instead.

| Example | Shows |
|---|---|
| `simple_llm.py` | `@trace` + OpenAI-style client instrumentation, hashed prompt, model step |
| `rag_app.py` | retrieval provenance (documents hashed to ids), embedding model, model step |
| `tool_agent.py` | `@tools.tool` decorator, prompt pinning, tool step with hashed arguments |
| `multi_agent.py` | parent → child agent execution (`child_run`), shared trace id, declared dependency |
| `mcp_workflow.py` | MCP session instrumentation (sync + async), server attestation |
| `enterprise_app.py` | environment/project tagging, sampling, batching config, HTTP mode, baseline JSON |

Run any example from the repository root:

```bash
python examples/simple_llm.py
python examples/rag_app.py
python examples/tool_agent.py
python examples/multi_agent.py
python examples/mcp_workflow.py
python examples/enterprise_app.py
```

All model/MCP/tool responses are **local deterministic fixtures** — nothing here
calls a live provider. Instrument real clients with the same `instrument()` calls.
