"""Run context — per-execution collection state (ContextVar-based)."""

from __future__ import annotations

import itertools
import random
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from types import TracebackType

from aegistrace.client import CollectorClient
from aegistrace.redaction import document_refs, hash_content

_current: ContextVar["RunContext | None"] = ContextVar("aegistrace_run", default=None)

_client: CollectorClient | None = None
_agent_ref: str = "unknown-agent"
_agent_version: str | None = None
_capture_content: bool = False
_sample_rate: float = 1.0
_environment: str | None = None
_project: str | None = None


def init(
    endpoint: str | None = None,
    api_key: str | None = None,
    sink=None,
    agent_ref: str = "unknown-agent",
    agent_version: str | None = None,
    capture_content: bool = False,
    sample_rate: float = 1.0,
    environment: str | None = None,
    project: str | None = None,
    **client_kwargs,
) -> CollectorClient:
    """Configure the global collector. HTTP mode (endpoint+api_key) or embedded
    sink (callable receiving event batches — used by tests and offline tools).

    Extra keyword args are forwarded to CollectorClient (max_retries, backoff_base,
    spool_path, background_flush, flush_interval, timeout, max_buffer)."""
    global _client, _agent_ref, _agent_version, _capture_content, _sample_rate
    global _environment, _project
    _client = CollectorClient(endpoint=endpoint, api_key=api_key, sink=sink, **client_kwargs)
    _agent_ref = agent_ref
    _agent_version = agent_version
    _capture_content = capture_content
    _sample_rate = min(1.0, max(0.0, float(sample_rate)))
    _environment = environment
    _project = project
    return _client


def get_client() -> CollectorClient:
    if _client is None:
        raise RuntimeError("aegistrace.init() was not called")
    return _client


class RunContext:
    def __init__(self, agent_ref: str | None = None, agent_version: str | None = None,
                 run_id: str | None = None, rerun_of: str | None = None,
                 trace_id: str | None = None, parent_run_id: str | None = None,
                 environment: str | None = None, project: str | None = None,
                 sample: bool | None = None) -> None:
        self.run_id = run_id or uuid.uuid4().hex[:16]
        self.trace_id = trace_id or uuid.uuid4().hex[:16]
        self.agent_ref = agent_ref or _agent_ref
        self.agent_version = agent_version or _agent_version
        self.sampled = (random.random() < _sample_rate) if sample is None else bool(sample)
        self._seq = itertools.count(1)
        self.finished = False
        self._client = get_client()
        if not self.sampled:
            return
        started: dict = {
            "agent_ref": self.agent_ref, "agent_version": self.agent_version,
            "trace_id": self.trace_id,
        }
        env = environment if environment is not None else _environment
        proj = project if project is not None else _project
        if env:
            started["environment"] = env
        if proj:
            started["project"] = proj
        if rerun_of:
            started["rerun_of"] = rerun_of
        if parent_run_id:
            started["parent_execution_id"] = parent_run_id
        self.emit("execution.started", started)

    @property
    def client(self) -> CollectorClient:
        return self._client

    def next_seq(self) -> int:
        return next(self._seq)

    def emit(self, kind: str, payload: dict, external_id: str | None = None) -> None:
        if not self.sampled:
            return
        self._client.emit({
            "kind": kind,
            "execution_external_id": external_id or self.run_id,
            "event_id": uuid.uuid4().hex,
            "schema_version": "2",
            "ts": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        })

    def record_step(self, kind: str, target: str, digest: str | None = None,
                    meta: dict | None = None, version: str | None = None,
                    duration_ms: float | None = None) -> dict:
        payload: dict = {"seq": self.next_seq(), "kind": kind, "target": target}
        if digest:
            payload["digest"] = digest
        if version:
            payload["version"] = version
        meta = dict(meta or {})
        if duration_ms is not None:
            meta["duration_ms"] = round(duration_ms, 3)
        if meta:
            payload["meta"] = meta
        self.emit("step.ended", payload)
        return payload

    def record_documents(self, refs: list[dict]) -> None:
        """Attach retrieved-document references as an observed document component."""
        self.emit("component.observed", {
            "kind": "document",
            "name": "retrieved-documents",
            "meta": {"documents": refs},
        })

    def declare_dependency(self, source: dict, target: dict,
                           relation: str | None = None) -> None:
        """Declare that component `source` depends on `target`
        (dicts: {kind, name, version?, digest?}); feeds blast-radius analysis."""
        payload = {"source": source, "target": target}
        if relation:
            payload["relation"] = relation
        self.emit("component.dependency", payload)

    def record_error(self, exc: BaseException) -> None:
        """Record an exception without leaking its message (hash only)."""
        self.record_step("custom", f"exception:{type(exc).__name__}",
                         meta={"error_type": type(exc).__name__,
                               "error_hash": hash_content(str(exc))})

    def record_output(self, output: object, output_kind: str = "text",
                      output_id: str | None = None) -> str:
        digest = hash_content(output)
        payload: dict = {"digest": digest, "output_kind": output_kind}
        if output_id:
            payload["output_id"] = output_id
        if _capture_content and isinstance(output, str):
            payload["content"] = output
        self.emit("output.produced", payload)
        return digest

    def pin_prompt(self, role: str, content: object) -> str:
        digest = hash_content(content)
        self.emit("prompt.pinned", {"role": role, "hash": digest})
        return digest

    def finish(self, status: str = "completed") -> None:
        if self.finished or not self.sampled:
            self.finished = True
            return
        self.finished = True
        self.emit("execution.finished", {"status": status}, external_id=self.run_id)
        self._client.flush()


def start_run(agent_ref: str | None = None, agent_version: str | None = None,
              run_id: str | None = None, rerun_of: str | None = None,
              trace_id: str | None = None, parent_run_id: str | None = None,
              environment: str | None = None, project: str | None = None,
              sample: bool | None = None) -> RunContext:
    ctx = RunContext(agent_ref=agent_ref, agent_version=agent_version,
                     run_id=run_id, rerun_of=rerun_of, trace_id=trace_id,
                     parent_run_id=parent_run_id, environment=environment,
                     project=project, sample=sample)
    _current.set(ctx)
    return ctx


@contextmanager
def child_run(agent_ref: str | None = None, agent_version: str | None = None,
              run_id: str | None = None, rerun_of: str | None = None,
              environment: str | None = None, project: str | None = None):
    """Agent-to-agent / sub-agent execution with parent linkage.

    Creates a child execution whose `parent_execution_id` is the current run id,
    sharing its trace_id, and restores the parent context on exit."""
    parent = _current.get()
    ctx = start_run(agent_ref=agent_ref, agent_version=agent_version, run_id=run_id,
                    rerun_of=rerun_of, environment=environment, project=project,
                    trace_id=parent.trace_id if parent else None,
                    parent_run_id=parent.run_id if parent else None)
    try:
        yield ctx
    except BaseException as exc:
        if not ctx.finished:
            ctx.record_error(exc)
            ctx.finish("failed")
        raise
    else:
        if not ctx.finished:
            ctx.finish("completed")
    finally:
        _current.set(parent)


def end_run() -> None:
    _current.set(None)


def current_run() -> RunContext | None:
    return _current.get()


def step(kind: str, target: str, digest: str | None = None, meta: dict | None = None,
         version: str | None = None) -> "StepSpan":
    """Record a step (sync or async context manager). Usage:
        with aegistrace.step("mcp", "mcp://crm", digest="sha256:..."):
            ...
        async with aegistrace.step("tool", "tool:search"):
            ...
    """
    return StepSpan(kind, target, digest=digest, meta=meta, version=version)


def pin_prompt(role: str, content: object) -> str | None:
    ctx = _current.get()
    if ctx is None:
        return None
    return ctx.pin_prompt(role, content)


class StepSpan:
    def __init__(self, kind: str, target: str, digest: str | None = None,
                 meta: dict | None = None, version: str | None = None) -> None:
        self.kind = kind
        self.target = target
        self.digest = digest
        self.meta = meta or {}
        self.version = version
        self._ctx: RunContext | None = None
        self._t0: float | None = None
        self.documents: list[dict] = []

    def record_documents(self, documents: list) -> "StepSpan":
        self.documents = document_refs(documents)
        return self

    def _record(self, exc: BaseException | None) -> None:
        if self._ctx is None or self._ctx.finished:
            return
        meta = dict(self.meta)
        if self.documents:
            meta["documents"] = self.documents
        duration = (time.perf_counter() - self._t0) * 1000 if self._t0 is not None else None
        if exc is not None:
            meta["error_type"] = type(exc).__name__
            meta["error_hash"] = hash_content(str(exc))
        self._ctx.record_step(self.kind, self.target, digest=self.digest,
                              meta=meta or None, version=self.version, duration_ms=duration)

    def __enter__(self) -> "StepSpan":
        self._ctx = _current.get()
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb: TracebackType | None) -> bool:
        self._record(exc)
        return False

    async def __aenter__(self) -> "StepSpan":
        self._ctx = _current.get()
        self._t0 = time.perf_counter()
        return self

    async def __aexit__(self, exc_type, exc, tb: TracebackType | None) -> bool:
        self._record(exc)
        return False
