"""Shared harness for the runnable examples (embedded sink or live backend)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import aegistrace  # noqa: E402


class Sink:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def __call__(self, batch: list[dict]) -> None:
        self.events.extend(batch)


def setup(agent_ref: str, **kwargs):
    """Init the SDK. Default: embedded sink. AEGISTRACE_EXTERNAL=1: real HTTP backend."""
    if os.environ.get("AEGISTRACE_EXTERNAL") == "1":
        endpoint = os.environ.get("AEGISTRACE_ENDPOINT", "http://127.0.0.1:8420")
        api_key = os.environ.get("AEGISTRACE_API_KEY", "")
        if not api_key:
            raise SystemExit("AEGISTRACE_EXTERNAL=1 requires AEGISTRACE_API_KEY")
        client = aegistrace.init(endpoint=endpoint, api_key=api_key, agent_ref=agent_ref, **kwargs)
        return client, None
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref=agent_ref, **kwargs)
    return None, sink


def summarize(sink: Sink | None, title: str) -> None:
    print(f"\n== {title} ==")
    if sink is None:
        print("events sent to the configured AegisTrace backend")
        return
    counts: dict[str, int] = {}
    for e in sink.events:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    for kind, n in sorted(counts.items()):
        print(f"  {kind:22s} x{n}")
    targets = [e["payload"].get("target") for e in sink.events if e["kind"] == "step.ended"]
    print("  steps:", ", ".join(str(t) for t in targets))
