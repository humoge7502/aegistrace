"""OpenAI integration — instrument a chat completions client (sync or async).

Usage:
    from aegistrace.integrations import openai as at_openai
    at_openai.instrument(openai_client)          # OpenAI() or AsyncOpenAI()

Every chat.completions.create call records a model step with the model identity
and hashed prompt. No raw content leaves the process (ADR-005). Streaming calls
are recorded at invocation time with meta.stream=True (usage is unavailable).
Stub-verified; live path UNVERIFIED without credentials.
"""

from __future__ import annotations

import functools
import inspect
import threading

from aegistrace.context import current_run
from aegistrace.integrations._failures import record_failure
from aegistrace.redaction import hash_content

_lock = threading.Lock()
_instrumented: set[int] = set()
_originals: dict[int, object] = {}


def _build_meta(kwargs: dict, provider: str = "openai") -> tuple[str, dict]:
    model = kwargs.get("model") or "unknown"
    messages = kwargs.get("messages")
    meta: dict = {"provider": provider}
    if messages is not None:
        meta["prompt_hash"] = hash_content(messages)
        meta["message_count"] = len(messages)
    if kwargs.get("stream"):
        meta["stream"] = True
    return str(model), meta


def _finish_meta(result, meta: dict) -> None:
    usage = getattr(result, "usage", None)
    if usage is not None:
        meta["usage"] = {
            "prompt_tokens": getattr(usage, "prompt_tokens", None),
            "completion_tokens": getattr(usage, "completion_tokens", None),
        }
    resp_id = getattr(result, "id", None)
    if resp_id:
        meta["completion_id"] = resp_id


def instrument(client) -> None:
    """Wrap client.chat.completions.create (idempotent per client instance)."""
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    original = client.chat.completions.create
    _originals[key] = original

    if inspect.iscoroutinefunction(original):
        @functools.wraps(original)
        async def async_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return await original(*args, **kwargs)
            model, meta = _build_meta(kwargs)
            try:
                result = await original(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"openai/{model}", meta, exc)
                raise
            _finish_meta(result, meta)
            if not run.finished:
                run.record_step("model", f"openai/{model}", meta=meta)
            return result

        client.chat.completions.create = async_wrapper
        return

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        run = current_run()
        if run is None:
            return original(*args, **kwargs)
        model, meta = _build_meta(kwargs)
        try:
            result = original(*args, **kwargs)
        except Exception as exc:
            record_failure(run, "model", f"openai/{model}", meta, exc)
            raise
        _finish_meta(result, meta)
        if run is not None and not run.finished:
            run.record_step("model", f"openai/{model}", meta=meta)
        return result

    client.chat.completions.create = wrapper


def uninstrument(client) -> None:
    """Test helper — restore the original method and allow re-instrumentation."""
    with _lock:
        _instrumented.discard(id(client))
        original = _originals.pop(id(client), None)
    if original is not None:
        client.chat.completions.create = original
