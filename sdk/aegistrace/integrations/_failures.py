"""Failure telemetry for provider/tool wrappers.

AegisTrace's contract is expected-vs-observed execution evidence, so a *failed*
model or tool invocation must still appear as an observed step. Without this, a
retried/failed call silently disappears from the execution path and the
recorded provenance looks clean when it is not.

Only the exception *type* and a SHA-256 hash of its message are recorded (never
the message itself), matching the SDK's hash-by-default redaction policy
(ADR-005).
"""

from __future__ import annotations

from aegistrace.redaction import hash_content


def record_failure(run, kind: str, target: str, meta: dict | None,
                   exc: BaseException, digest: str | None = None) -> None:
    """Record a failed step, then let the caller re-raise the original exception."""
    if run is None or getattr(run, "finished", False):
        return
    failure_meta = dict(meta or {})
    failure_meta["error_type"] = type(exc).__name__
    failure_meta["error_hash"] = hash_content(str(exc))
    failure_meta["failed"] = True
    try:
        run.record_step(kind, target, digest=digest, meta=failure_meta)
    except Exception:  # noqa: BLE001 - telemetry must never mask the provider error
        pass
