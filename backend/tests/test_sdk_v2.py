"""SDK v2 tests: event envelope, async, child runs, sampling, retries, spool,
dependencies, new provider integrations, canonical hashing, offline verifier."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import aegistrace  # noqa: E402
from aegistrace.integrations import azure_openai as at_azure  # noqa: E402
from aegistrace.integrations import bedrock as at_bedrock  # noqa: E402
from aegistrace.integrations import gemini as at_gemini  # noqa: E402
from aegistrace.integrations import huggingface as at_hf  # noqa: E402
from aegistrace.integrations import langchain as at_langchain  # noqa: E402
from aegistrace.integrations import litellm as at_litellm  # noqa: E402
from aegistrace.integrations import llama_index as at_llama  # noqa: E402
from aegistrace.verify import verify_certificate_document  # noqa: E402


class Sink:
    def __init__(self):
        self.batches: list[list[dict]] = []

    def __call__(self, batch):
        self.batches.append(batch)

    @property
    def events(self):
        return [e for b in self.batches for e in b]


def reset_sdk():
    aegistrace.context._client = None
    aegistrace.context._current.set(None)


def test_event_envelope_has_ids_schema_and_timestamps():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="env-agent")

    @aegistrace.trace
    def run():
        with aegistrace.step("model", "m1"):
            pass
        return "out"

    run()
    events = sink.events
    assert events
    ids = set()
    for e in events:
        assert e["schema_version"] == "2"
        assert e["ts"].endswith("+00:00")
        assert e["event_id"] and e["event_id"] not in ids
        ids.add(e["event_id"])


def test_async_trace_and_async_step():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="async-agent")

    @aegistrace.trace
    async def run():
        async with aegistrace.step("retrieval", "kb://docs") as s:
            await asyncio.sleep(0)
            s.record_documents([{"id": "d1", "text": "hello"}])
        return "async result"

    result = asyncio.run(run())
    assert result == "async result"
    kinds = [e["kind"] for e in sink.events]
    assert kinds[0] == "execution.started" and kinds[-1] == "execution.finished"
    step = next(e for e in sink.events if e["kind"] == "step.ended")
    assert step["payload"]["meta"]["duration_ms"] >= 0
    assert "async result" not in str(sink.events)


def test_async_exception_marks_failed_and_records_error():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="async-agent")

    @aegistrace.trace
    async def broken():
        raise RuntimeError("secret failure detail")

    try:
        asyncio.run(broken())
    except RuntimeError:
        pass
    fin = sink.events[-1]
    assert fin["kind"] == "execution.finished"
    assert fin["payload"]["status"] == "failed"
    err_step = next(e for e in sink.events if e["kind"] == "step.ended")
    assert err_step["payload"]["meta"]["error_type"] == "RuntimeError"
    assert "secret failure detail" not in str(sink.events)


def test_step_exception_captured_without_raw_message():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink)

    @aegistrace.trace
    def run():
        try:
            with aegistrace.step("tool", "tool:explode"):
                raise ValueError("do not leak this")
        except ValueError:
            pass
        return "recovered"

    assert run() == "recovered"
    step = next(e for e in sink.events if e["kind"] == "step.ended")
    assert step["payload"]["meta"]["error_type"] == "ValueError"
    assert "do not leak this" not in str(sink.events)


def test_child_run_links_parent_and_shares_trace():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="parent-agent")
    captured = {}

    @aegistrace.trace
    def run():
        parent = aegistrace.current_run()
        captured["parent_id"] = parent.run_id
        captured["trace_id"] = parent.trace_id
        with aegistrace.child_run(agent_ref="sub-agent") as child:
            captured["child_id"] = child.run_id
            captured["child_trace"] = child.trace_id
            child.record_step("model", "sub-model")
        parent.record_step("tool", "after-child")
        return "done"

    run()
    started = {e["execution_external_id"]: e for e in sink.events if e["kind"] == "execution.started"}
    assert started[captured["parent_id"]]["payload"]["trace_id"] == captured["trace_id"]
    child_start = started[captured["child_id"]]["payload"]
    assert child_start["parent_execution_id"] == captured["parent_id"]
    assert child_start["trace_id"] == captured["trace_id"]
    assert captured["child_trace"] == captured["trace_id"]
    # steps after the child run are recorded under the parent execution
    after = next(e for e in sink.events if e["kind"] == "step.ended" and e["payload"]["target"] == "after-child")
    assert after["execution_external_id"] == captured["parent_id"]
    # child finished event exists
    assert any(e["kind"] == "execution.finished" and e["execution_external_id"] == captured["child_id"]
               for e in sink.events)


def test_sampling_zero_suppresses_events():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, sample_rate=0.0)

    @aegistrace.trace
    def run():
        with aegistrace.step("model", "m1"):
            pass
        return "out"

    assert run() == "out"
    assert sink.events == []


def test_declare_dependency_emits_component_dependency_event():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="dep-agent")
    ctx = aegistrace.start_run()
    ctx.declare_dependency({"kind": "tool", "name": "tool:email"},
                           {"kind": "mcp_server", "name": "mcp://crm"}, relation="invokes")
    ctx.finish()
    aegistrace.end_run()
    ev = next(e for e in sink.events if e["kind"] == "component.dependency")
    assert ev["payload"]["source"]["name"] == "tool:email"
    assert ev["payload"]["target"]["name"] == "mcp://crm"
    assert ev["payload"]["relation"] == "invokes"


def test_canonical_hash_matches_backend():
    from backend.app.graph.service import hash_content as backend_hash
    from aegistrace.redaction import hash_content as sdk_hash
    obj = {"b": [1, 2, {"z": "é"}], "a": {"nested": True}}
    assert sdk_hash(obj) == backend_hash(obj)
    assert sdk_hash("text") == backend_hash("text")


def test_retry_backoff_and_spool_drain(tmp_path):
    from aegistrace.client import CollectorClient

    class Resp:
        status_code = 200
        text = "ok"

        def raise_for_status(self):
            return None

    class FakeHTTP:
        def __init__(self, failures):
            self.failures = failures
            self.calls = []

        def post(self, url, headers=None, json=None):
            self.calls.append(json)
            if self.failures > 0:
                self.failures -= 1
                raise RuntimeError("connection reset")
            return Resp()

    # retry succeeds on the second attempt
    cc = CollectorClient(endpoint="http://fake", api_key="k", max_retries=3, backoff_base=0)
    fake = FakeHTTP(failures=1)
    cc._client = fake
    cc.emit({"kind": "x", "payload": {}})
    assert len(fake.calls) == 2
    assert cc.pending() == 0

    # all attempts fail -> buffered + spooled; later success drains the spool
    spool = tmp_path / "spool.jsonl"
    cc2 = CollectorClient(endpoint="http://fake", api_key="k", max_retries=2, backoff_base=0,
                          spool_path=spool)
    fake2 = FakeHTTP(failures=5)
    cc2._client = fake2
    cc2.emit({"kind": "first", "payload": {}})
    assert spool.exists() and spool.read_text(encoding="utf-8").strip()
    assert cc2.pending() >= 1
    fake2.failures = 0
    cc2.emit({"kind": "second", "payload": {}})
    sent = fake2.calls[-1]["events"]
    assert {e["kind"] for e in sent} == {"first", "second"}
    assert not spool.exists()
    assert cc2.pending() == 0


def test_new_provider_integrations_record_model_steps():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="provider-agent")

    # Gemini
    class FakeGemini:
        model_name = "gemini-2.0-flash"

        def generate_content(self, contents=None, **kw):
            return {"text": "answer", "usage_metadata": {"prompt_token_count": 3}}

    gm = FakeGemini()
    at_gemini.instrument(gm)

    # Azure OpenAI
    class FakeCompletions:
        def create(self, **kw):
            return type("R", (), {"usage": type("U", (), {"prompt_tokens": 1, "completion_tokens": 2})(), "id": "c1"})()

    class FakeAzure:
        def __init__(self):
            self.chat = type("C", (), {})()
            self.chat.completions = FakeCompletions()

    az = FakeAzure()
    at_azure.instrument(az, deployment="my-deployment")

    # Bedrock
    class FakeBedrock:
        def converse(self, **kw):
            return {"output": "ok", "usage": {"inputTokens": 4, "outputTokens": 5}}

    br = FakeBedrock()
    at_bedrock.instrument(br)

    # Hugging Face
    class FakeHF:
        model = "meta-llama/demo"

        def chat_completion(self, **kw):
            return type("R", (), {"usage": {"prompt_tokens": 2}})()

    hf = FakeHF()
    at_hf.instrument(hf)

    # LiteLLM module
    class FakeLiteLLM:
        def completion(self, **kw):
            return {"usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    ll = FakeLiteLLM()
    at_litellm.instrument(ll)

    @aegistrace.trace
    def run():
        gm.generate_content(contents="secret prompt")
        az.chat.completions.create(model="gpt-4o", messages=[{"role": "user", "content": "secret"}])
        br.converse(modelId="anthropic.claude", messages=[{"role": "user", "content": "hi"}])
        hf.chat_completion(messages=[{"role": "user", "content": "hi"}])
        ll.completion(model="gpt-4o-mini", messages=[{"role": "user", "content": "hi"}])
        return "ok"

    run()
    steps = [e for e in sink.events if e["kind"] == "step.ended" and e["payload"]["kind"] == "model"]
    targets = [s["payload"]["target"] for s in steps]
    assert "google/gemini-2.0-flash" in targets
    assert "azure/gpt-4o" in targets
    assert "bedrock/anthropic.claude" in targets
    assert "hf/meta-llama/demo" in targets
    assert "litellm/gpt-4o-mini" in targets
    for s in steps:
        assert s["payload"]["meta"]["prompt_hash"].startswith("sha256:")
    assert "secret prompt" not in str(sink.events)


def test_langchain_and_llamaindex_handlers_record_steps():
    reset_sdk()
    sink = Sink()
    aegistrace.init(sink=sink, agent_ref="framework-agent")
    lc = at_langchain.AegisTraceCallbackHandler()
    llama = at_llama.AegisTraceLlamaIndexHandler()

    class FakeDoc:
        page_content = "retrieved policy text"

    @aegistrace.trace
    def run():
        lc.on_llm_start({"name": "ChatOpenAI", "kwargs": {"model_name": "gpt-4o"}}, ["hello prompt"])
        lc.on_llm_end(None)
        lc.on_tool_start({"name": "calculator"}, "2+2")
        lc.on_tool_end("4")
        lc.on_retriever_start({"name": "kb"}, "policy?")
        lc.on_retriever_end([FakeDoc()])
        llama.on_event_start("LLM", {"model_name": "llama-3"}, event_id="e1")
        llama.on_event_end("LLM", {"response": "hi"}, event_id="e1")
        llama.on_event_start("FUNCTION_CALL", {"tool_name": "search", "tool_kwargs": {"q": "x"}}, event_id="e2")
        llama.on_event_end("FUNCTION_CALL", {}, event_id="e2")
        llama.on_event_start("RETRIEVE", {"query_str": "hello"}, event_id="e3")
        llama.on_event_end("RETRIEVE", {"nodes": ["node text"]}, event_id="e3")
        return "done"

    run()
    steps = [e for e in sink.events if e["kind"] == "step.ended"]
    targets = {s["payload"]["target"] for s in steps}
    assert "langchain/gpt-4o" in targets
    assert "tool:calculator" in targets
    assert "retriever:kb" in targets
    assert "llama_index/llama-3" in targets
    assert "tool:search" in targets
    retrieval_steps = [s for s in steps if s["payload"]["kind"] == "retrieval"]
    assert retrieval_steps and retrieval_steps[0]["payload"]["meta"]["documents"]
    assert "retrieved policy text" not in str(sink.events)


def test_verify_certificate_document_roundtrip():
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from aegistrace.verify import canonical_json

    key = Ed25519PrivateKey.generate()
    pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": "execution:run-1", "digest": {"sha256": "a" * 64}}],
        "predicateType": "https://aegistrace.dev/attestations/execution-trust/v1",
        "predicate": {"trust_state": "TRUSTED"},
    }
    sig = base64.b64encode(key.sign(canonical_json(stmt))).decode()
    doc = {"statement": stmt, "signature": sig, "status": "ACTIVE", "key_id": "k1"}
    result = verify_certificate_document(doc, public_pem=pem, execution_fingerprint="sha256:" + "a" * 64)
    assert result["valid"] is True, result
    # tampered statement fails
    bad = json.loads(json.dumps(doc))
    bad["statement"]["predicate"]["trust_state"] = "FORGED"
    assert verify_certificate_document(bad, public_pem=pem)["valid"] is False
    # fingerprint mismatch fails
    assert verify_certificate_document(doc, public_pem=pem,
                                       execution_fingerprint="sha256:" + "b" * 64)["valid"] is False
    # revoked status fails
    revoked = {**doc, "status": "REVOKED"}
    assert verify_certificate_document(revoked, public_pem=pem)["valid"] is False
    # missing key is a clear failure, never silent success
    assert verify_certificate_document(doc)["valid"] is False
