"""Google Gemini / Generative AI integration.

Supports:
  - `google.generativeai.GenerativeModel` (wrap an instance: instrument(model))
  - `google.genai.Client` (wrap client.models.generate_content: instrument_client(client))

Records a model step with model identity and hashed prompt; no raw content leaves
the process. Stub-verified in tests; live-provider paths are UNVERIFIED until run
with real credentials.
"""

from __future__ import annotations

import functools
import inspect
import threading

from aegistrace.context import current_run
from aegistrace.redaction import hash_content

_lock = threading.Lock()
_instrumented: set[int] = set()


def _usage_meta(meta: dict, result) -> None:
    usage = getattr(result, "usage_metadata", None)
    if usage is None and isinstance(result, dict):
        usage = result.get("usage_metadata") or result.get("usage")
    if usage is not None:
        meta["usage"] = {
            k: getattr(usage, k, None) if not isinstance(usage, dict) else usage.get(k)
            for k in ("prompt_token_count", "candidates_token_count", "input_tokens", "output_tokens")
        }


def instrument(model, model_name: str | None = None) -> None:
    """Wrap a GenerativeModel instance (generate_content / generate_content_async)."""
    key = id(model)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    name = model_name or getattr(model, "model_name", None) or getattr(model, "_model_name", "unknown")

    def _meta(args, kwargs):
        contents = kwargs.get("contents", args[0] if args else None)
        return {"provider": "google", "prompt_hash": hash_content(contents),
                "model": str(name)}

    if hasattr(model, "generate_content"):
        original = model.generate_content

        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return original(*args, **kwargs)
            meta = _meta(args, kwargs)
            result = original(*args, **kwargs)
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{name}", meta=meta)
            return result

        model.generate_content = wrapper

    if hasattr(model, "generate_content_async"):
        original_async = model.generate_content_async

        @functools.wraps(original_async)
        async def async_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return await original_async(*args, **kwargs)
            meta = _meta(args, kwargs)
            result = await original_async(*args, **kwargs)
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{name}", meta=meta)
            return result

        model.generate_content_async = async_wrapper


def instrument_client(client, model_name: str = "unknown") -> None:
    """Wrap `google.genai.Client().models.generate_content`."""
    models = getattr(client, "models", None)
    if models is None or not hasattr(models, "generate_content"):
        raise TypeError("client.models.generate_content not found")
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    original = models.generate_content
    is_async = inspect.iscoroutinefunction(original)

    if is_async:
        @functools.wraps(original)
        async def awrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return await original(*args, **kwargs)
            target_model = kwargs.get("model") or model_name
            meta = {"provider": "google", "prompt_hash": hash_content(kwargs.get("contents", args[0] if args else None))}
            result = await original(*args, **kwargs)
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{str(target_model).split('/')[-1]}", meta=meta)
            return result

        models.generate_content = awrapper
    else:
        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return original(*args, **kwargs)
            target_model = kwargs.get("model") or model_name
            meta = {"provider": "google", "prompt_hash": hash_content(kwargs.get("contents", args[0] if args else None))}
            result = original(*args, **kwargs)
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{str(target_model).split('/')[-1]}", meta=meta)
            return result

        models.generate_content = wrapper


def uninstrument(model) -> None:
    with _lock:
        _instrumented.discard(id(model))
