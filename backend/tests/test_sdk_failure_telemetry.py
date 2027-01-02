"""SDK failure telemetry: a failed model/tool call must still appear as an observed step.

Agentic-engineering regression from the agent-architecture-audit: failed provider and
tool calls used to raise with zero steps recorded, hiding them from the execution path.
Every wrapper must record one errored step (error_type + error_hash only, never the
message) and re-raise the original exception unchanged.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import aegistrace  # noqa: E402
from aegistrace.integrations import _failures  # noqa: E402
from aegistrace.integrations import anthropic as at_anthropic  # noqa: E402
from aegistrace.integrations import azure_openai as at_azure  # noqa: E402
from aegistrace.integrations import bedrock as at_bedrock  # noqa: E402
from aegistrace.integrations import gemini as at_gemini  # noqa: E402
from aegistrace.integrations import huggingface as at_hf  # noqa: E402
from aegistrace.integrations import litellm as at_litellm  # noqa: E402
from aegistrace.integrations import mcp as at_mcp  # noqa: E402
from aegistrace.integrations import openai as at_openai  # noqa: E402


class Sink:
    def __init__(self):
        self.events: list[dict] = []

    def __call__(self, batch):
        self.events.extend(batch)

    def steps(self):
        return [e["payload"] for e in self.events if e["kind"] == "step.ended"]

    def errored_steps(self):
        return [s for s in self.steps() if (s.get("meta") or {}).get("error_type")]


@contextmanager
def run_with_sink():
    aegistrace.context._client = None
    aegistrace.context._current.set(None)
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="failure-telemetry-test")
    try:
        with aegistrace.child_run(agent_ref="failure-telemetry-test"):
            yield sink
    finally:
        aegistrace.context._client = None
        aegistrace.context._current.set(None)


def _boom(*args, **kwargs):
    raise ValueError("secret-provider-message-12345")


def test_record_failure_only_hashes_message_and_never_masks():
    class FakeRun:
        finished = False

        def __init__(self):
            self.calls = []

        def record_step(self, kind, target, digest=None, meta=None):
            self.calls.append((kind, target, digest, meta))

    run = FakeRun()
    exc = ValueError("super-secret-token")
    _failures.record_failure(run, "model", "openai/gpt", {"provider": "openai"}, exc)
    kind, target, _digest, meta = run.calls[0]
    assert kind == "model" and target == "openai/gpt"
    assert meta["error_type"] == "ValueError" and meta["failed"] is True
    assert meta["error_hash"].startswith("sha256:")
    assert "super-secret-token" not in str(meta)
    assert meta["provider"] == "openai"

    # telemetry failure must never mask the original provider exception
    class ExplodingRun:
        finished = False

        def record_step(self, *a, **k):
            raise RuntimeError("telemetry down")

    _failures.record_failure(ExplodingRun(), "model", "x", None, exc)

    # finished run: nothing recorded
    finished = FakeRun()
    finished.finished = True
    _failures.record_failure(finished, "model", "x", None, exc)
    assert finished.calls == []


def test_openai_sync_and_async_failure_records_step_and_reraises():
    class Completions:
        def create(self, **kwargs):
            _boom()

    class Client:
        def __init__(self):
            self.chat = type("C", (), {"completions": Completions()})()

    c = Client()
    at_openai.instrument(c)
    with run_with_sink() as sink:
        with pytest.raises(ValueError, match="secret-provider-message-12345"):
            c.chat.completions.create(model="gpt-5", messages=[{"role": "user", "content": "hi"}])
    errored = sink.errored_steps()
    assert len(errored) == 1
    step = errored[0]
    assert step["target"] == "openai/gpt-5" and step["kind"] == "model"
    assert step["meta"]["error_type"] == "ValueError" and step["meta"]["failed"] is True
    assert "secret-provider-message" not in str(step)
    at_openai.uninstrument(c)

    class AsyncCompletions:
        async def create(self, **kwargs):
            _boom()

    class AsyncClient:
        def __init__(self):
            self.chat = type("C", (), {"completions": AsyncCompletions()})()

    ac = AsyncClient()
    at_openai.instrument(ac)
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            asyncio.run(ac.chat.completions.create(model="gpt-async", messages=[]))
    assert sink.errored_steps()[0]["target"] == "openai/gpt-async"
    at_openai.uninstrument(ac)


def test_anthropic_sync_and_async_failure_records_step():
    class Messages:
        def create(self, **kwargs):
            _boom()

    class Client:
        def __init__(self):
            self.messages = Messages()

    c = Client()
    at_anthropic.instrument(c)
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            c.messages.create(model="claude-sonnet", messages=[])
    step = sink.errored_steps()[0]
    assert step["target"] == "anthropic/claude-sonnet" and step["meta"]["error_type"] == "ValueError"
    at_anthropic.uninstrument(c)

    class AsyncMessages:
        async def create(self, **kwargs):
            _boom()

    class AsyncClient:
        def __init__(self):
            self.messages = AsyncMessages()

    ac = AsyncClient()
    at_anthropic.instrument(ac)
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            asyncio.run(ac.messages.create(model="claude-async", messages=[]))
    assert sink.errored_steps()[0]["target"] == "anthropic/claude-async"
    at_anthropic.uninstrument(ac)


def test_mcp_sync_and_async_failure_records_step():
    class Sess:
        def call_tool(self, name, arguments=None, **kwargs):
            _boom()

    s = Sess()
    at_mcp.instrument_session(s, server="mcp://crm")
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            s.call_tool("find_customer", {"id": 1})
    step = sink.errored_steps()[0]
    assert step["kind"] == "mcp" and step["target"] == "mcp://crm"
    assert step["meta"]["tool"] == "find_customer" and step["meta"]["failed"] is True
    assert step["meta"]["args_hash"].startswith("sha256:")
    at_mcp.uninstrument(s)

    class AsyncSess:
        async def call_tool(self, name, arguments=None, **kwargs):
            _boom()

    asess = AsyncSess()
    at_mcp.instrument_session(asess, server="mcp://async")
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            asyncio.run(asess.call_tool("lookup", {}))
    assert sink.errored_steps()[0]["target"] == "mcp://async"
    at_mcp.uninstrument(asess)


def test_litellm_sync_and_async_failure_records_step():
    class Mod:
        @staticmethod
        def completion(*args, **kwargs):
            _boom()

        @staticmethod
        async def acompletion(*args, **kwargs):
            _boom()

    m = Mod()
    at_litellm.instrument(m)
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            m.completion(model="gpt-4o-mini", messages=[])
    assert sink.errored_steps()[0]["target"] == "litellm/gpt-4o-mini"
    at_litellm.uninstrument(m)


def test_bedrock_azure_hf_and_gemini_failures_record_(  ):
    class BedrockClient:
        def converse(self, **kwargs):
            _boom()

    b = BedrockClient()
    at_bedrock.instrument(b)
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            b.converse(modelId="anthropic.claude-v2", messages=[])
    assert sink.errored_steps()[0]["target"] == "bedrock/anthropic.claude-v2"
    at_bedrock.uninstrument(b)

    class Completions:
        def create(self, **kwargs):
            _boom()

    class AzureClient:
        def __init__(self):
            self.chat = type("C", (), {"completions": Completions()})()

    az = AzureClient()
    at_azure.instrument(az, deployment="dep-1")
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            az.chat.completions.create(model="gpt-4o", messages=[])
    assert sink.errored_steps()[0]["target"] == "azure/gpt-4o"
    at_azure.uninstrument(az)

    class HFClient:
        def chat_completion(self, **kwargs):
            _boom()

    hf = HFClient()
    at_hf.instrument(hf, model="llama-3")
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            hf.chat_completion(model="llama-3", messages=[])
    assert sink.errored_steps()[0]["target"] == "hf/llama-3"
    at_hf.uninstrument(hf)

    class GenModel:
        model_name = "gemini-2.0"

        def generate_content(self, *args, **kwargs):
            _boom()

    gm = GenModel()
    at_gemini.instrument(gm)
    with run_with_sink() as sink:
        with pytest.raises(ValueError):
            gm.generate_content("hello")
    assert sink.errored_steps()[0]["target"] == "google/gemini-2.0"
    at_gemini.uninstrument(gm)
