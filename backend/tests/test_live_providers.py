"""Environment-gated live provider conformance tests (C-2).

These tests exercise real provider SDKs only when credentials are explicitly
configured; otherwise they skip cleanly so CI stays hermetic and honest. They
never log or persist credentials.

Environment variables:
  AEGISTRACE_LIVE_OPENAI_KEY       OpenAI API key (optional OPENAI_BASE_URL)
  AEGISTRACE_LIVE_ANTHROPIC_KEY    Anthropic API key
  AEGISTRACE_LIVE_GEMINI_KEY       Google API key (google-genai package required)

Run locally:
  $env:AEGISTRACE_LIVE_OPENAI_KEY="sk-..."
  pytest backend/tests/test_live_providers.py -q -rs
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import aegistrace  # noqa: E402


class _Sink:
    def __init__(self):
        self.events: list[dict] = []

    def __call__(self, batch):
        self.events.extend(batch)

    def steps(self):
        return [e["payload"] for e in self.events if e["kind"] == "step.ended"]


def _run_sink():
    aegistrace.context._client = None
    aegistrace.context._current.set(None)
    sink = _Sink()
    aegistrace.init(sink=sink, agent_ref="live-conformance")
    return sink


@pytest.mark.skipif(not os.environ.get("AEGISTRACE_LIVE_OPENAI_KEY"),
                    reason="AEGISTRACE_LIVE_OPENAI_KEY not set (live provider test skipped)")
def test_live_openai_records_model_step():
    from openai import OpenAI

    from aegistrace.integrations import openai as at_openai

    base_url = os.environ.get("OPENAI_BASE_URL")
    client = OpenAI(api_key=os.environ["AEGISTRACE_LIVE_OPENAI_KEY"], base_url=base_url)
    at_openai.instrument(client)
    sink = _run_sink()
    try:
        with aegistrace.child_run(agent_ref="live-conformance"):
            resp = client.chat.completions.create(
                model=os.environ.get("AEGISTRACE_LIVE_OPENAI_MODEL", "gpt-4o-mini"),
                messages=[{"role": "user", "content": "Reply with the single word: ok"}],
                max_tokens=5,
            )
        assert resp.choices
        steps = sink.steps()
        assert any(s["kind"] == "model" and s["target"].startswith("openai/") for s in steps), steps
    finally:
        at_openai.uninstrument(client)
        aegistrace.context._client = None
        aegistrace.context._current.set(None)


@pytest.mark.skipif(not os.environ.get("AEGISTRACE_LIVE_ANTHROPIC_KEY"),
                    reason="AEGISTRACE_LIVE_ANTHROPIC_KEY not set (live provider test skipped)")
def test_live_anthropic_records_model_step():
    from anthropic import Anthropic

    from aegistrace.integrations import anthropic as at_anthropic

    client = Anthropic(api_key=os.environ["AEGISTRACE_LIVE_ANTHROPIC_KEY"])
    at_anthropic.instrument(client)
    sink = _run_sink()
    try:
        with aegistrace.child_run(agent_ref="live-conformance"):
            resp = client.messages.create(
                model=os.environ.get("AEGISTRACE_LIVE_ANTHROPIC_MODEL", "claude-3-5-haiku-latest"),
                max_tokens=5,
                messages=[{"role": "user", "content": "Reply with the single word: ok"}],
            )
        assert resp
        steps = sink.steps()
        assert any(s["kind"] == "model" and s["target"].startswith("anthropic/") for s in steps), steps
    finally:
        at_anthropic.uninstrument(client)
        aegistrace.context._client = None
        aegistrace.context._current.set(None)


@pytest.mark.skipif(not os.environ.get("AEGISTRACE_LIVE_GEMINI_KEY"),
                    reason="AEGISTRACE_LIVE_GEMINI_KEY not set (live provider test skipped)")
def test_live_gemini_records_model_step():
    from google import genai

    from aegistrace.integrations import gemini as at_gemini

    client = genai.Client(api_key=os.environ["AEGISTRACE_LIVE_GEMINI_KEY"])
    at_gemini.instrument_client(client)
    sink = _run_sink()
    try:
        with aegistrace.child_run(agent_ref="live-conformance"):
            resp = client.models.generate_content(
                model=os.environ.get("AEGISTRACE_LIVE_GEMINI_MODEL", "gemini-2.0-flash"),
                contents="Reply with the single word: ok",
            )
        assert resp
        steps = sink.steps()
        assert any(s["kind"] == "model" and s["target"].startswith("google/") for s in steps), steps
    finally:
        at_gemini.uninstrument(client)
        aegistrace.context._client = None
        aegistrace.context._current.set(None)
