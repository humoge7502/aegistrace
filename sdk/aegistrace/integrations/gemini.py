"""Google Gemini / Generative AI integration.

Supports:
  - `google.generativeai.GenerativeModel` (wrap an instance: instrument(model))
  - `google.genai.Client` (wrap client.models.generate_content: instrument_client(client))
  - `client.aio.models.generate_content` async surface via instrument_client

Records a model step with model identity and hashed prompt; no raw content leaves
the process. Stub-verified in tests; live-provider paths are UNVERIFIED until run
with real credentials.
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
_originals: dict[int, dict[str, object]] = {}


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
    saved: dict[str, object] = {}
    _originals[key] = saved
    name = model_name or getattr(model, "model_name", None) or getattr(model, "_model_name", "unknown")

    def _meta(args, kwargs):
        contents = kwargs.get("contents", args[0] if args else None)
        return {"provider": "google", "prompt_hash": hash_content(contents),
                "model": str(name)}

    if hasattr(model, "generate_content"):
        original = model.generate_content
        saved["generate_content"] = original

        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return original(*args, **kwargs)
            meta = _meta(args, kwargs)
            try:
                result = original(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"google/{name}", meta, exc)
                raise
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{name}", meta=meta)
            return result

        model.generate_content = wrapper

    if hasattr(model, "generate_content_async"):
        original_async = model.generate_content_async
        saved["generate_content_async"] = original_async

        @functools.wraps(original_async)
        async def async_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return await original_async(*args, **kwargs)
            meta = _meta(args, kwargs)
            try:
                result = await original_async(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"google/{name}", meta, exc)
                raise
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{name}", meta=meta)
            return result

        model.generate_content_async = async_wrapper


def _wrap_genai(parent, attr: str, original, model_name: str):
    if inspect.iscoroutinefunction(original):
        @functools.wraps(original)
        async def awrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return await original(*args, **kwargs)
            target_model = kwargs.get("model") or model_name
            meta = {"provider": "google",
                    "prompt_hash": hash_content(kwargs.get("contents", args[0] if args else None))}
            try:
                result = await original(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"google/{str(target_model).split('/')[-1]}", meta, exc)
                raise
            _usage_meta(meta, result)
            if not run.finished:
                run.record_step("model", f"google/{str(target_model).split('/')[-1]}", meta=meta)
            return result

        setattr(parent, attr, awrapper)
        return

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        run = current_run()
        if run is None:
            return original(*args, **kwargs)
        target_model = kwargs.get("model") or model_name
        meta = {"provider": "google",
                "prompt_hash": hash_content(kwargs.get("contents", args[0] if args else None))}
        try:
            result = original(*args, **kwargs)
        except Exception as exc:
            record_failure(run, "model", f"google/{str(target_model).split('/')[-1]}", meta, exc)
            raise
        _usage_meta(meta, result)
        if not run.finished:
            run.record_step("model", f"google/{str(target_model).split('/')[-1]}", meta=meta)
        return result

    setattr(parent, attr, wrapper)


def instrument_client(client, model_name: str = "unknown") -> None:
    """Wrap `google.genai.Client().models.generate_content` (sync and async).

    Also wraps `client.aio.models.generate_content` when the client exposes it
    (the real google-genai async surface).
    """
    models = getattr(client, "models", None)
    if models is None or not hasattr(models, "generate_content"):
        raise TypeError("client.models.generate_content not found")
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    saved: dict[str, object] = {"models.generate_content": models.generate_content}
    _originals[key] = saved
    _wrap_genai(models, "generate_content", models.generate_content, model_name)

    aio = getattr(client, "aio", None)
    aio_models = getattr(aio, "models", None) if aio is not None else None
    for attr in ("generate_content", "generate_content_async"):
        aio_orig = getattr(aio_models, attr, None) if aio_models is not None else None
        if aio_orig is None or not inspect.iscoroutinefunction(aio_orig):
            continue
        saved[f"aio.models.{attr}"] = aio_orig
        _wrap_genai(aio_models, attr, aio_orig, model_name)


def uninstrument(model) -> None:
    with _lock:
        _instrumented.discard(id(model))
        saved = _originals.pop(id(model), None)
    if not saved:
        return
    for path, original in saved.items():
        if path == "models.generate_content":
            model.models.generate_content = original  # type: ignore[method-assign]
        elif path.startswith("aio.models."):
            setattr(model.aio.models, path.split(".", 2)[2], original)
        else:
            setattr(model, path, original)
