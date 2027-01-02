"""Azure OpenAI integration — instrument an AzureOpenAI client.

AzureOpenAI exposes the same `client.chat.completions.create(...)` surface as the
OpenAI SDK; this wrapper labels the provider as `azure_openai` and records the
deployment/model name. Stub-verified; live path UNVERIFIED without credentials.
"""

from __future__ import annotations

import functools
import threading

from aegistrace.context import current_run
from aegistrace.integrations._failures import record_failure
from aegistrace.redaction import hash_content

_lock = threading.Lock()
_instrumented: set[int] = set()
_originals: dict[int, object] = {}


def instrument(client, deployment: str | None = None) -> None:
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)
    original = client.chat.completions.create
    _originals[key] = original

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        run = current_run()
        if run is None:
            return original(*args, **kwargs)
        model = kwargs.get("model") or deployment or (args[0] if args else "unknown")
        messages = kwargs.get("messages")
        meta: dict = {"provider": "azure_openai"}
        if messages is not None:
            meta["prompt_hash"] = hash_content(messages)
            meta["message_count"] = len(messages)
        if deployment:
            meta["deployment"] = deployment
        try:
            result = original(*args, **kwargs)
        except Exception as exc:
            record_failure(run, "model", f"azure/{model}", meta, exc)
            raise
        usage = getattr(result, "usage", None)
        if usage is not None:
            meta["usage"] = {"prompt_tokens": getattr(usage, "prompt_tokens", None),
                             "completion_tokens": getattr(usage, "completion_tokens", None)}
        if run is not None and not run.finished:
            run.record_step("model", f"azure/{model}", meta=meta)
        return result

    client.chat.completions.create = wrapper


def uninstrument(client) -> None:
    with _lock:
        _instrumented.discard(id(client))
        original = _originals.pop(id(client), None)
    if original is not None:
        client.chat.completions.create = original
