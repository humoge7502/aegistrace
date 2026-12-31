"""Example 6 — enterprise-style application.

Shows the production configuration surface:
  - environment / project tagging on every execution (baseline selection is
    environment-aware on the backend)
  - sampling, batching/retry/spool configuration
  - failed execution handling (error recorded without leaking message content)
  - the expected-execution baseline JSON to register, and how to export +
    independently verify evidence for a finished execution

Default mode uses an embedded sink. Set AEGISTRACE_EXTERNAL=1 plus
AEGISTRACE_ENDPOINT / AEGISTRACE_API_KEY to send to a live backend.
"""

from __future__ import annotations

import json
import os
import tempfile

import aegistrace
from aegistrace.integrations import tools as at_tools
from _harness import setup, summarize

BASELINE = {
    "agent_ref": "enterprise-support-agent",
    "agent_version": "2.1.0",
    "environment": "production",
    "mode": "sequence",
    "steps": [
        {"seq": 1, "kind": "model", "target": "gpt-4o-mini@2026-01"},
        {"seq": 2, "kind": "retrieval", "target": "kb://handbook"},
        {"seq": 3, "kind": "tool", "target": "tool:create_ticket"},
    ],
    "allowed": {"model": ["gpt-4o-mini@2026-01"], "retrieval": ["kb://handbook"],
                "tools": ["tool:create_ticket"]},
    "component_digests": {"gpt-4o-mini@2026-01": "sha256:" + "1" * 64,
                          "tool:create_ticket": "sha256:" + "3" * 64},
    "prompt_hashes": {"system": "sha256:" + "a" * 64},
    "allowed_destinations": ["tickets.internal.example"],
}


@at_tools.tool("create_ticket", digest="sha256:" + "3" * 64)
def create_ticket(title: str, priority: str) -> str:
    return f"TICKET-{abs(hash(title)) % 10000}"


@aegistrace.trace
def handle_request(question: str) -> str:
    aegistrace.pin_prompt("system", "Triage the request and open a ticket when needed.")
    with aegistrace.step("retrieval", "kb://handbook") as s:
        s.record_documents([{"id": "handbook-7", "text": "Ticket priorities: P1 outage, P2 degraded."}])
    ticket = create_ticket(title=question[:60], priority="P2")
    return f"created {ticket}"


@aegistrace.trace
def failing_request() -> str:
    with aegistrace.step("tool", "tool:create_ticket"):
        raise RuntimeError("upstream ticket API returned 503 (do-not-leak-detail)")
    return "unreachable"  # pragma: no cover


def main() -> None:
    spool = os.path.join(tempfile.gettempdir(), "aegistrace-example-spool.jsonl")
    _, sink = setup(
        "enterprise-support-agent",
        agent_version="2.1.0",
        environment="production",
        project="support-assistant",
        sample_rate=1.0,
        max_retries=3,
        backoff_base=0.05,
        spool_path=spool,
    )
    print("registered baseline JSON (POST /api/v1/baselines):")
    print(json.dumps(BASELINE, indent=2)[:600] + "\n  ...")

    print(handle_request("Checkout is failing for all users"))
    try:
        failing_request()
    except RuntimeError as exc:  # the SDK already recorded the failure
        print(f"failed execution recorded: {type(exc).__name__}")

    summarize(sink, "enterprise_app.py")
    if sink is not None:
        assert all("do-not-leak-detail" not in str(e) for e in sink.events)
        started = [e for e in sink.events if e["kind"] == "execution.started"]
        assert all(p["payload"].get("environment") == "production" for p in started)
        assert all(p["payload"].get("project") == "support-assistant" for p in started)
    else:
        print(
            "Next steps against the live backend:\n"
            "  1. POST the baseline above to /api/v1/baselines\n"
            "  2. export evidence: GET /api/v1/executions/<id>/evidence\n"
            "  3. verify offline: aegistrace-verify bundle bundle.json --public-key operator.pem"
        )


if __name__ == "__main__":
    main()
