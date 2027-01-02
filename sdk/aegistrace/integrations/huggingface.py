"""Hugging Face Integration — instrument a huggingface_hub InferenceClient.

Wraps `chat_completion` / `chat_completions` and `text_generation`.
Stub-verified; live path UNVERIFIED without an HF token.
"""

from __future__ import annotations

import functools
import threading

from aegistrace.context import current_run
from aegistrace.integrations._failures import record_failure
from aegistrace.redaction import hash_content

_lock = threading.Lock()
_instrumented: set[int] = set()
_originals: dict[int, dict[str, object]] = {}


def instrument(client, model: str | None = None) -> None:
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    default_model = model or getattr(client, "model", None) or "unknown"

    def _wrap(method_name: str, target_builder, prompt_builder):
        original = getattr(client, method_name, None)
        if original is None:
            return
        _originals.setdefault(key, {})[method_name] = original

        @functools.wraps(original)
        def wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return original(*args, **kwargs)
            meta = {"provider": "huggingface", "prompt_hash": hash_content(prompt_builder(args, kwargs))}
            try:
                result = original(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"hf/{target_builder(kwargs)}", meta, exc)
                raise
            usage = getattr(result, "usage", None)
            if usage is not None:
                meta["usage"] = {
                    "prompt_tokens": getattr(usage, "prompt_tokens", None) or (usage.get("prompt_tokens") if isinstance(usage, dict) else None),
                    "completion_tokens": getattr(usage, "completion_tokens", None) or (usage.get("completion_tokens") if isinstance(usage, dict) else None),
                }
            if not run.finished:
                run.record_step("model", f"hf/{target_builder(kwargs)}", meta=meta)
            return result

        setattr(client, method_name, wrapper)

    _wrap("chat_completion", lambda kw: kw.get("model") or default_model,
          lambda a, kw: kw.get("messages", a[0] if a else None))
    _wrap("text_generation", lambda kw: kw.get("model") or default_model,
          lambda a, kw: kw.get("prompt", a[0] if a else None))


def uninstrument(client) -> None:
    with _lock:
        _instrumented.discard(id(client))
        saved = _originals.pop(id(client), None)
    for attr, original in (saved or {}).items():
        setattr(client, attr, original)
