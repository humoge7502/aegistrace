"""Example 3 — tool-using agent: @tools.tool decorator, prompt pinning, hashed arguments."""

from __future__ import annotations

import aegistrace
from aegistrace.integrations import tools as at_tools
from _harness import setup, summarize

SENT: list[dict] = []


@at_tools.tool("send_email")
def send_email(to: str, subject: str, body: str) -> str:
    """Local fixture tool — records the call instead of sending anything."""
    SENT.append({"to": to, "subject": subject})
    return f"queued email to {to}"


@at_tools.tool("lookup_customer")
def lookup_customer(customer_id: str) -> dict:
    return {"id": customer_id, "plan": "gold", "email": "customer@example.test"}


@aegistrace.trace
def support_agent(customer_id: str, question: str) -> str:
    aegistrace.pin_prompt("system", "Resolve support requests using approved tools only.")
    customer = lookup_customer(customer_id)
    reply = f"Hello {customer['id']}, we have processed your request: {question}"
    send_email(to=customer["email"], subject="Your support request", body=reply)
    return reply


def main() -> None:
    _, sink = setup("tool-agent-example")
    print(support_agent("C-123", "refund request"))
    print(f"emails queued: {len(SENT)}")
    summarize(sink, "tool_agent.py")
    assert sink is None or all("customer@example.test" not in str(e) for e in sink.events)


if __name__ == "__main__":
    main()
