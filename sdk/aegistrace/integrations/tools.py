"""Tool decorator — record local tool/function invocations as steps."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any

from aegistrace.context import current_run
from aegistrace.redaction import hash_content


def tool(name: str | None = None, digest: str | None = None) -> Callable:
    """Decorator: @aegistrace.tool("send_email") — records a tool step with
    hashed arguments on every call while a run is active. Supports sync and
    async functions."""

    def decorator(func: Callable) -> Callable:
        tool_name = name or func.__name__

        if inspect.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                run = current_run()
                try:
                    result = await func(*args, **kwargs)
                except Exception as exc:
                    if run is not None and not run.finished:
                        run.record_step("tool", tool_name, digest=digest, meta={
                            "error_type": type(exc).__name__,
                            "args_hash": hash_content({"args": args, "kwargs": kwargs}),
                        })
                    raise
                if run is not None and not run.finished:
                    run.record_step("tool", tool_name, digest=digest, meta={
                        "args_hash": hash_content({"args": args, "kwargs": kwargs}),
                    })
                return result

            return async_wrapper

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            run = current_run()
            try:
                result = func(*args, **kwargs)
            except Exception as exc:
                if run is not None and not run.finished:
                    run.record_step("tool", tool_name, digest=digest, meta={
                        "error_type": type(exc).__name__,
                        "args_hash": hash_content({"args": args, "kwargs": kwargs}),
                    })
                raise
            if run is not None and not run.finished:
                run.record_step("tool", tool_name, digest=digest, meta={
                    "args_hash": hash_content({"args": args, "kwargs": kwargs}),
                })
            return result

        return wrapper

    return decorator
