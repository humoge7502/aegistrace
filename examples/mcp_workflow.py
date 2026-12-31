"""Example 5 — MCP workflow: instrumented MCP client session + server attestation.

`instrument_session` wraps `session.call_tool` (sync or async). `attest_server`
records the MCP server identity/digest so expected-vs-observed digest checks can
run against the registered baseline.
"""

from __future__ import annotations

import asyncio
import hashlib

import aegistrace
from aegistrace.integrations import mcp as at_mcp
from _harness import setup, summarize

SERVER = "mcp://crm-fixture"
SERVER_DIGEST = "sha256:" + hashlib.sha256(b"crm-fixture-build-1.0").hexdigest()


class FixtureMCPSession:
    """Mimics an MCP client session's `call_tool` coroutine."""

    async def call_tool(self, name: str, arguments: dict | None = None):
        await asyncio.sleep(0)
        if name == "lookup_customer":
            return {"customer_id": (arguments or {}).get("id"), "tier": "gold"}
        return {"error": f"unknown tool {name}"}


async def run_async() -> str:
    session = FixtureMCPSession()
    at_mcp.instrument_session(session, SERVER)
    return await session.call_tool("lookup_customer", {"id": "C-123"})


@aegistrace.trace
def run_sync() -> str:
    """Sync wrapper so the example works under @trace (async call via asyncio.run)."""
    at_mcp.attest_server(SERVER, "1.0.0", SERVER_DIGEST)
    result = asyncio.run(run_async())
    return f"customer tier: {result['tier']}"


def main() -> None:
    _, sink = setup("mcp-workflow-example")
    print(run_sync())
    summarize(sink, "mcp_workflow.py")
    if sink is not None:
        mcp_steps = [e for e in sink.events if e["kind"] == "step.ended" and e["payload"].get("kind") == "mcp"]
        assert len(mcp_steps) == 2
        assert any((s["payload"].get("meta") or {}).get("tool") == "lookup_customer" for s in mcp_steps)
        assert any(s["payload"].get("digest") == SERVER_DIGEST for s in mcp_steps)


if __name__ == "__main__":
    main()
