"""The @trace decorator — one-line agent instrumentation (sync and async)."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any

from aegistrace.context import current_run, end_run, start_run


def trace(func: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap an agent entrypoint. Records execution.started / step events emitted
    inside / output.produced (hash of the return value) / execution.finished.
    Supports sync functions, async functions and (async) context managers are
    handled through `aegistrace.step`."""

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            if current_run() is not None:
                return await func(*args, **kwargs)
            start_run()
            try:
                result = await func(*args, **kwargs)
                ctx = current_run()
                if ctx is not None:
                    ctx.record_output(result)
                    ctx.finish("completed")
                return result
            except BaseException as exc:
                ctx = current_run()
                if ctx is not None:
                    ctx.record_error(exc)
                    ctx.finish("failed")
                raise
            finally:
                end_run()

        return async_wrapper

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if current_run() is not None:
            # nested @trace: treat as a plain call to avoid double accounting
            return func(*args, **kwargs)
        start_run()
        try:
            result = func(*args, **kwargs)
            ctx = current_run()
            if ctx is not None:
                ctx.record_output(result)
                ctx.finish("completed")
            return result
        except BaseException as exc:
            ctx = current_run()
            if ctx is not None:
                ctx.record_error(exc)
                ctx.finish("failed")
            raise
        finally:
            end_run()

    return wrapper
