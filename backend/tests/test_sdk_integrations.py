"""SDK integration tests: Anthropic, Gemini client/async, LiteLLM, LangChain,
LlamaIndex, MCP, tools, RAG, and uninstrument restoration.

All provider SDKs are replaced with controlled local fakes — no network calls and
no credentials are required. Live-provider paths remain unverified until run against
real APIs.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import aegistrace  # noqa: E402
from aegistrace.integrations import anthropic as at_anthropic  # noqa: E402
from aegistrace.integrations import gemini as at_gemini  # noqa: E402
from aegistrace.integrations import langchain as at_langchain  # noqa: E402
from aegistrace.integrations import litellm as at_litellm  # noqa: E402
from aegistrace.integrations import llama_index as at_llama  # noqa: E402
from aegistrace.integrations import mcp as at_mcp  # noqa: E402
from aegistrace.integrations import openai as at_openai  # noqa: E402
from aegistrace.integrations import rag as at_rag  # noqa: E402
from aegistrace.integrations import tools as at_tools  # noqa: E402


class Sink:
    def __init__(self):
        self.batches: list[list[dict]] = []

    def __call__(self, batch):
        self.batches.append(batch)

    @property
    def events(self):
        return [e for b in self.batches for e in b]

    def steps(self):
        return [e["payload"] for e in self.events if e["kind"] == "step.ended"]


@contextmanager
def active_run():
    with aegistrace.child_run(agent_ref="integration-test"):
        yield


def reset():
    aegistrace.context._client = None
    aegistrace.context._current.set(None)


# --- Anthropic ----------------------------------------------------------------

class FakeUsage:
    input_tokens = 11
    output_tokens = 7


class FakeMessages:
    def create(self, **kwargs):
        return {"usage": FakeUsage(), "id": "msg_1"}


class FakeAnthropicClient:
    def __init__(self):
        self.messages = FakeMessages()


class FakeAsyncMessages:
    async def create(self, **kwargs):
        return {"usage": FakeUsage(), "id": "msg_async"}


class FakeAsyncAnthropicClient:
    def __init__(self):
        self.messages = FakeAsyncMessages()


def test_anthropic_sync_records_model_step_and_restores_on_uninstrument():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="anthropic-agent")
    client = FakeAnthropicClient()
    at_anthropic.instrument(client)
    with active_run():
        out = client.messages.create(model="claude-test", system="sys", messages=[{"role": "user", "content": "hi"}])
        assert out["id"] == "msg_1"
        client.messages.create(model="claude-test", stream=True, messages=[])
    steps = [s for s in sink.steps() if s["kind"] == "model"]
    assert any("anthropic/claude-test" in s["target"] for s in steps)
    assert any(s["meta"].get("stream") is True for s in steps)
    assert any("system_prompt_hash" in s["meta"] for s in steps)
    # raw prompt text never sent
    assert "hi" not in str(sink.events)
    at_anthropic.uninstrument(client)
    # after uninstrument, calling outside run works and wrapper is removed
    assert client.messages.create(model="claude-test")["id"] == "msg_1"


def test_anthropic_async_records_model_step():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="anthropic-async")
    client = FakeAsyncAnthropicClient()
    at_anthropic.instrument(client)

    async def run():
        with active_run():
            return await client.messages.create(model="claude-async", messages=[{"role": "user", "content": "x"}])

    out = asyncio.run(run())
    assert out["id"] == "msg_async"
    steps = [s for s in sink.steps() if s["kind"] == "model"]
    assert steps and steps[0]["target"] == "anthropic/claude-async"
    at_anthropic.uninstrument(client)


def test_anthropic_noop_outside_run():
    reset()
    client = FakeAnthropicClient()
    at_anthropic.instrument(client)
    assert client.messages.create(model="x")["id"] == "msg_1"
    at_anthropic.uninstrument(client)


# --- Gemini -------------------------------------------------------------------

class FakeModels:
    def generate_content(self, model=None, contents=None, **kw):
        return {"usage_metadata": {"prompt_token_count": 3, "candidates_token_count": 2}}


class FakeAioModels:
    async def generate_content(self, model=None, contents=None, **kw):
        return {"usage_metadata": {"prompt_token_count": 4, "candidates_token_count": 1}}


class FakeAio:
    def __init__(self):
        self.models = FakeAioModels()


class FakeGenaiClient:
    def __init__(self):
        self.models = FakeModels()
        self.aio = FakeAio()


def test_gemini_genai_client_sync_and_async():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="gemini-agent")
    client = FakeGenaiClient()
    at_gemini.instrument_client(client, model_name="gemini-2.0-flash")

    async def run():
        with active_run():
            r1 = client.models.generate_content(contents="hello")
            r2 = await client.aio.models.generate_content(contents="hello async")
            return r1, r2

    r1, r2 = asyncio.run(run())
    assert "usage_metadata" in r1 and "usage_metadata" in r2
    steps = [s for s in sink.steps() if s["kind"] == "model"]
    assert len(steps) == 2
    assert all(s["target"] == "google/gemini-2.0-flash" for s in steps)
    assert "hello" not in str(sink.events)
    at_gemini.uninstrument(client)


def test_gemini_instrument_rejects_client_without_models():
    try:
        at_gemini.instrument_client(object())
    except TypeError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected TypeError")


# --- LiteLLM ------------------------------------------------------------------

class FakeLiteLLM:
    def __init__(self):
        self.calls = 0

    def completion(self, **kwargs):
        self.calls += 1
        return {"usage": {"prompt_tokens": 5, "completion_tokens": 3}, "choices": []}

    async def acompletion(self, **kwargs):
        self.calls += 1
        return {"usage": {"prompt_tokens": 6, "completion_tokens": 2}, "choices": []}


def test_litellm_sync_and_async_and_uninstrument():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="litellm-agent")
    mod = FakeLiteLLM()
    at_litellm.instrument(mod)

    async def run():
        with active_run():
            mod.completion(model="gpt-x", messages=[{"role": "user", "content": "secret"}])
            await mod.acompletion(model="gpt-y", messages=[{"role": "user", "content": "secret2"}], stream=True)

    asyncio.run(run())
    steps = [s for s in sink.steps() if s["kind"] == "model"]
    assert {s["target"] for s in steps} == {"litellm/gpt-x", "litellm/gpt-y"}
    assert any(s["meta"].get("stream") is True for s in steps)
    assert any(s["meta"].get("usage", {}).get("prompt_tokens") == 5 for s in steps)
    assert "secret" not in str(sink.events)
    at_litellm.uninstrument(mod)
    assert mod.completion(model="gpt-x")["choices"] == []


# --- LangChain / LlamaIndex callback handlers ---------------------------------

class FakeDoc:
    def __init__(self, content):
        self.page_content = content


def test_langchain_callback_handler_llm_tool_retriever():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="langchain-agent")
    h = at_langchain.AegisTraceCallbackHandler()
    with active_run():
        h.on_llm_start({"kwargs": {"model_name": "lc-model"}}, ["prompt text"])
        h.on_llm_end({"generations": [[{"text": "answer"}]]})
        h.on_tool_start({"name": "search"}, "query string")
        h.on_tool_end("result text")
        h.on_retriever_start({"name": "kb"}, query="q")
        h.on_retriever_end([FakeDoc("doc body")])
    steps = sink.steps()
    kinds = {s["kind"] for s in steps}
    assert {"model", "tool", "retrieval"} <= kinds
    assert any("lc-model" in s["target"] for s in steps if s["kind"] == "model")
    assert any("prompt text" not in str(s) for s in steps)
    assert "prompt text" not in str(sink.events)
    assert "doc body" not in str(sink.events)


def test_langchain_error_callbacks_record_without_raw_message():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="langchain-err")
    h = at_langchain.AegisTraceCallbackHandler()
    with active_run():
        h.on_llm_start({"kwargs": {"model_name": "m"}}, ["p"])
        h.on_llm_error(RuntimeError("secret error text"))
        h.on_tool_start({"name": "t"}, "x")
        h.on_tool_error(ValueError("secret tool error"))
        h.on_retriever_start({"name": "r"}, query="q")
        h.on_retriever_error(KeyError("secret retriever error"))
    assert "secret" not in str(sink.events)
    assert len(sink.steps()) >= 3


def test_llama_index_handler_model_tool_retrieval():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="llama-agent")
    h = at_llama.AegisTraceLlamaIndexHandler()
    with active_run():
        h.on_event_start("LLM_START", payload={"model_name": "llama-m", "prompt": "secret prompt"}, event_id="e1")
        h.on_event_end("LLM_END", payload={"response": "secret response"}, event_id="e1")
        h.on_event_start("TOOL_START", payload={"tool_name": "calc", "tool_kwargs": {"x": 1}}, event_id="e2")
        h.on_event_end("TOOL_END", payload={}, event_id="e2")
        h.on_event_start("RETRIEVE_START", payload={"query_str": "secret query"}, event_id="e3")
        h.on_event_end("RETRIEVE_END", payload={"nodes": [{"text": "secret doc"}]}, event_id="e3")
    steps = sink.steps()
    kinds = {s["kind"] for s in steps}
    assert {"model", "tool", "retrieval"} <= kinds
    assert "secret" not in str(sink.events)


# --- MCP ----------------------------------------------------------------------

class FakeToolResult:
    content = []


class FakeMcpSession:
    def __init__(self):
        self.calls = 0

    def call_tool(self, name, arguments=None, **kwargs):
        self.calls += 1
        return FakeToolResult()


class FakeAsyncMcpSession:
    def __init__(self):
        self.calls = 0

    async def call_tool(self, name, arguments=None, **kwargs):
        self.calls += 1
        return FakeToolResult()


def test_mcp_session_instrument_sync_and_async():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="mcp-agent")
    s = FakeMcpSession()
    at_mcp.instrument_session(s, server="mcp://crm")
    with active_run():
        s.call_tool("lookup", {"id": "customer-secret"})
        at_mcp.attest_server("mcp://crm", "1.0", "sha256:" + "a" * 64)
        at_mcp.attest_tool("tool:search", digest="sha256:" + "b" * 64)
    steps = [p for p in sink.steps() if p["kind"] == "mcp"]
    assert len(steps) >= 1 and steps[0]["target"] == "mcp://crm"
    assert steps[0]["meta"]["tool"] == "lookup"
    assert "customer-secret" not in str(sink.events)
    assert any(p["kind"] == "tool" for p in sink.steps())

    async def run_async():
        asession = FakeAsyncMcpSession()
        at_mcp.instrument_session(asession, server="mcp://async")
        with active_run():
            await asession.call_tool("lookup", {"id": 1})

    asyncio.run(run_async())
    assert any(p["target"] == "mcp://async" for p in sink.steps() if p["kind"] == "mcp")


# --- @tool decorator + RAG ----------------------------------------------------

def test_tool_decorator_sync_async_and_error():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="tool-agent")

    @at_tools.tool("send_email", digest="sha256:" + "c" * 64)
    def send(to):
        return f"sent:{to}"

    @at_tools.tool("async_tool")
    async def at():
        return 42

    @at_tools.tool("boom")
    def boom():
        raise RuntimeError("secret failure")

    with active_run():
        assert send("alice@example.test") == "sent:alice@example.test"
        assert asyncio.run(at()) == 42
        try:
            boom()
        except RuntimeError:
            pass
    steps = [p for p in sink.steps() if p["kind"] == "tool"]
    assert [p["target"] for p in steps] == ["send_email", "async_tool", "boom"]
    assert steps[2]["meta"]["error_type"] == "RuntimeError"
    assert "alice@example.test" not in str(sink.events)
    assert "secret failure" not in str(sink.events)


def test_rag_integration_records_document_refs():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="rag-agent")
    with active_run():
        refs = at_rag.record_retrieval(
            "kb://policies", [{"id": "d1", "text": "policy body"}], embedding_model="embed-1"
        )
    assert refs and refs[0]["id"] == "d1" and refs[0]["hash"].startswith("sha256:")
    steps = sink.steps()
    assert steps and steps[0]["kind"] == "retrieval"
    assert steps[0]["meta"]["embedding_model"] == "embed-1"
    assert "policy body" not in str(sink.events)


def test_openai_uninstrument_restores_original():
    reset()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="openai-agent")

    class FakeCompletions:
        def create(self, **kw):
            return {"id": "cmpl"}

    class FakeClient:
        def __init__(self):
            self.chat = type("Chat", (), {"completions": FakeCompletions()})()

    client = FakeClient()
    original = client.chat.completions.create
    at_openai.instrument(client)
    assert client.chat.completions.create is not original
    with active_run():
        client.chat.completions.create(model="gpt-test", messages=[{"role": "user", "content": "hi"}])
    assert any(s["target"] == "openai/gpt-test" for s in sink.steps())
    at_openai.uninstrument(client)
    assert client.chat.completions.create == original
