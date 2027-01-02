"""Anthropic integration â€” instrument a messages client (sync or async).

Usage:
    from aegistrace.integrations import anthropic as at_anthropic
    at_anthropic.instrument(client)     # Anthropic() or AsyncAnthropic()

Records a model step with hashed prompt and system-prompt hash. Streaming calls
are recorded at invocation time with meta.stream=True. Stub-verified; live path
UNVERIFIED without credentials.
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


def _build_meta(kwargs: dict) -> tuple[str, dict]:
    model = kwargs.get("model") or "unknown"
    meta: dict = {"provider": "anthropic"}
    system = kwargs.get("system")
    messages = kwargs.get("messages")
    if system:
        meta["system_prompt_hash"] = hash_content(system)
    if messages is not None:
        meta["prompt_hash"] = hash_content(messages)
    if kwargs.get("stream"):
        meta["stream"] = True
    return str(model), meta


def _usage(meta: dict, result) -> None:
    usage = getattr(result, "usage", None)
    if usage is None:
        return
    meta["usage"] = {"input_tokens": getattr(usage, "input_tokens", None),
                     "output_tokens": getattr(usage, "output_tokens", None)}


def instrument(client) -> None:
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    original = client.messages.create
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
                record_failure(run, "model", f"anthropic/{model}", meta, exc)
                raise
            _usage(meta, result)
            if not run.finished:
                run.record_step("model", f"anthropic/{model}", meta=meta)
            return result

        client.messages.create = async_wrapper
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
            record_failure(run, "model", f"anthropic/{model}", meta, exc)
            raise
        _usage(meta, result)
        if not run.finished:
            run.record_step("model", f"anthropic/{model}", meta=meta)
        return result

    client.messages.create = wrapper


def uninstrument(client) -> None:
    with _lock:
        _instrumented.discard(id(client))
        original = _originals.pop(id(client), None)
    if original is not None:
        client.messages.create = original
