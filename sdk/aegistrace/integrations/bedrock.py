"""AWS Bedrock integration — instrument a boto3 `bedrock-runtime` client.

Wraps `converse` (and `converse_stream` wrapper return) and `invoke_model`.
Records the modelId and hashed prompt/body; captures token usage when present.
Stub-verified; live path UNVERIFIED without AWS credentials.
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


def instrument(client) -> None:
    key = id(client)
    with _lock:
        if key in _instrumented:
            return
        _instrumented.add(key)

    if hasattr(client, "converse"):
        original = client.converse
        _originals.setdefault(key, {})["converse"] = original

        @functools.wraps(original)
        def converse_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return original(*args, **kwargs)
            model_id = kwargs.get("modelId") or kwargs.get("model_id") or "unknown"
            meta: dict = {"provider": "bedrock",
                          "prompt_hash": hash_content(kwargs.get("messages") or kwargs.get("prompt"))}
            try:
                result = original(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"bedrock/{model_id}", meta, exc)
                raise
            usage = (result or {}).get("usage") if isinstance(result, dict) else getattr(result, "usage", None)
            if isinstance(usage, dict):
                meta["usage"] = {"input_tokens": usage.get("inputTokens"),
                                 "output_tokens": usage.get("outputTokens")}
            if not run.finished:
                run.record_step("model", f"bedrock/{model_id}", meta=meta)
            return result

        client.converse = converse_wrapper

    if hasattr(client, "invoke_model"):
        original_invoke = client.invoke_model
        _originals.setdefault(key, {})["invoke_model"] = original_invoke

        @functools.wraps(original_invoke)
        def invoke_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return original_invoke(*args, **kwargs)
            model_id = kwargs.get("modelId") or kwargs.get("model_id") or "unknown"
            meta = {"provider": "bedrock", "prompt_hash": hash_content(kwargs.get("body")),
                    "operation": "invoke_model"}
            try:
                result = original_invoke(*args, **kwargs)
            except Exception as exc:
                record_failure(run, "model", f"bedrock/{model_id}", meta, exc)
                raise
            if not run.finished:
                run.record_step("model", f"bedrock/{model_id}", meta=meta)
            return result

        client.invoke_model = invoke_wrapper


def uninstrument(client) -> None:
    with _lock:
        _instrumented.discard(id(client))
        saved = _originals.pop(id(client), None)
    for attr, original in (saved or {}).items():
        setattr(client, attr, original)
