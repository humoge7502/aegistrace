"""Example 4 — multi-agent application: a parent orchestrator invoking a sub-agent.

`child_run` opens a linked execution: same trace_id, `parent_execution_id` set to
the parent run. The declared dependency (sub-agent -> model) feeds blast-radius
analysis on the backend.
"""

from __future__ import annotations

import aegistrace
from _harness import setup, summarize


def research_agent(topic: str) -> str:
    with aegistrace.child_run(agent_ref="research-subagent", agent_version="1.0") as child:
        child.record_step("model", "researcher-model@2")
        child.record_step("retrieval", "kb://market-reports")
        child.declare_dependency(
            {"kind": "agent", "name": "research-subagent"},
            {"kind": "model", "name": "researcher-model@2"},
        )
        return f"notes on {topic}"


def writer_agent(topic: str, notes: str) -> str:
    with aegistrace.child_run(agent_ref="writer-subagent", agent_version="1.0") as child:
        child.record_step("model", "writer-model@1")
        return f"draft about {topic}: {notes}"


@aegistrace.trace
def orchestrator(topic: str) -> str:
    parent = aegistrace.current_run()
    assert parent is not None
    aegistrace.pin_prompt("system", "Coordinate research and writing sub-agents.")
    notes = research_agent(topic)
    draft = writer_agent(topic, notes)
    parent.record_step("model", "orchestrator-model@1")
    return draft


def main() -> None:
    _, sink = setup("multi-agent-example")
    print(orchestrator("quarterly outlook"))
    summarize(sink, "multi_agent.py")
    if sink is not None:
        starts = {e["execution_external_id"]: e["payload"] for e in sink.events if e["kind"] == "execution.started"}
        child_starts = [p for p in starts.values() if p.get("parent_execution_id")]
        assert len(child_starts) == 2
        assert len({p["trace_id"] for p in starts.values()}) == 1  # shared trace


if __name__ == "__main__":
    main()
