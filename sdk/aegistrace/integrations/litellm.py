"""LiteLLM integration — wrap `litellm.completion` / `litellm.acompletion`.

Pass the imported module (`import litellm; at_litellm.instrument(litellm)`) or
call with no argument to use the installed `litellm` package. Records a model
step labelled `litellm/<model>`. Stub-verified; live path UNVERIFIED.
"""

from __future__ import annotations

import functools
import inspect

from aegistrace.context import current_run
from aegistrace.redaction import hash_content


def _usage(meta: dict, result) -> None:
    usage = getattr(result, "usage", None)
    if usage is None and isinstance(result, dict):
        usage = result.get("usage")
    if usage is None:
        return
    get = (lambda k: usage.get(k)) if isinstance(usage, dict) else (lambda k: getattr(usage, k, None))
    meta["usage"] = {"prompt_tokens": get("prompt_tokens"), "completion_tokens": get("completion_tokens")}


def instrument(module=None) -> None:
    if module is None:
        import litellm as module  # type: ignore[no-redef]
    if getattr(module, "_aegistrace_instrumented", False):
        return

    completion = getattr(module, "completion", None)
    if completion is not None:
        @functools.wraps(completion)
        def completion_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return completion(*args, **kwargs)
            model = kwargs.get("model") or (args[0] if args else "unknown")
            meta = {"provider": "litellm",
                    "prompt_hash": hash_content(kwargs.get("messages", kwargs.get("prompt")))}
            result = completion(*args, **kwargs)
            _usage(meta, result)
            if not run.finished:
                run.record_step("model", f"litellm/{model}", meta=meta)
            return result

        module.completion = completion_wrapper

    acompletion = getattr(module, "acompletion", None)
    if acompletion is not None and inspect.iscoroutinefunction(acompletion):
        @functools.wraps(acompletion)
        async def acompletion_wrapper(*args, **kwargs):
            run = current_run()
            if run is None:
                return await acompletion(*args, **kwargs)
            model = kwargs.get("model") or (args[0] if args else "unknown")
            meta = {"provider": "litellm",
                    "prompt_hash": hash_content(kwargs.get("messages", kwargs.get("prompt")))}
            result = await acompletion(*args, **kwargs)
            _usage(meta, result)
            if not run.finished:
                run.record_step("model", f"litellm/{model}", meta=meta)
            return result

        module.acompletion = acompletion_wrapper

    module._aegistrace_instrumented = True
