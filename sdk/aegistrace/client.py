"""Collector client — batched event delivery (HTTP) or embedded sink.

Fail-safe behavior: on transport failure events stay buffered locally (bounded),
are optionally persisted to a JSONL spool file, and are retried with exponential
backoff. Unreported executions are UNKNOWN server-side — the backend never
silently trusts missing provenance (ADR-003).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable

import httpx


class CollectorClient:
    def __init__(
        self,
        endpoint: str | None = None,
        api_key: str | None = None,
        sink: Callable[[list[dict]], None] | None = None,
        timeout: float = 5.0,
        max_buffer: int = 10_000,
        max_retries: int = 3,
        backoff_base: float = 0.05,
        spool_path: str | Path | None = None,
        background_flush: bool = False,
        flush_interval: float = 1.0,
    ) -> None:
        if sink is None and not (endpoint and api_key):
            raise ValueError("provide endpoint+api_key or an embedded sink")
        self.endpoint = (endpoint or "").rstrip("/")
        self.api_key = api_key
        self.sink = sink
        self.timeout = timeout
        self.max_retries = max(1, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))
        self._buffer: list[dict] = []
        self._lock = threading.Lock()
        self._max_buffer = max(1, max_buffer)
        self._spool = Path(spool_path) if spool_path else None
        self._client = httpx.Client(timeout=timeout) if endpoint else None
        self._bg = bool(background_flush) and sink is None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if self._bg:
            self._thread = threading.Thread(target=self._flush_loop, name="aegistrace-sdk-flush",
                                            daemon=True)
            self._thread.start()
        self.flush_interval = max(0.05, float(flush_interval))

    # --- delivery -----------------------------------------------------------------

    def emit(self, event: dict) -> None:
        with self._lock:
            if len(self._buffer) >= self._max_buffer:
                self._buffer.pop(0)  # bounded: drop oldest rather than grow unbounded
            self._buffer.append(event)
            if self._bg:
                return
            batch = self._buffer
            self._buffer = []
        if self.sink is not None:
            self.sink(batch)
            return
        self._post(batch)

    def _flush_loop(self) -> None:  # pragma: no cover - thread timing is nondeterministic
        while not self._stop.wait(self.flush_interval):
            try:
                self.flush()
            except Exception:
                pass

    def _spool_path_exists(self) -> bool:
        return self._spool is not None and self._spool.exists()

    def _read_spool(self) -> list[dict]:
        if not self._spool_path_exists():
            return []
        events: list[dict] = []
        try:
            for line in self._spool.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except OSError:
            return []
        return events[-self._max_buffer:]

    def _write_spool(self, events: list[dict]) -> None:
        if self._spool is None:
            return
        try:
            self._spool.parent.mkdir(parents=True, exist_ok=True)
            trimmed = events[-self._max_buffer:]
            self._spool.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in trimmed),
                                   encoding="utf-8")
        except OSError:
            pass

    def _clear_spool(self) -> None:
        if self._spool is not None and self._spool.exists():
            try:
                self._spool.unlink()
            except OSError:
                pass

    def _post(self, batch: list[dict]) -> None:
        assert self._client is not None and self.api_key
        # merge any previously spooled events first, then this batch (bounded)
        spooled = self._read_spool() if self._spool is not None else []
        combined = (spooled + batch)[-self._max_buffer:]

        for attempt in range(self.max_retries):
            try:
                resp = self._client.post(
                    f"{self.endpoint}/api/v1/events/batch",
                    headers={"X-API-Key": self.api_key},
                    json={"events": combined},
                )
                if resp.status_code in (400, 401, 403, 404, 422):
                    # permanent client error: retrying the same payload cannot succeed.
                    # Drop it rather than poison the spool forever; callers see a warning.
                    import warnings
                    warnings.warn(
                        f"aegistrace: collector rejected {len(combined)} event(s) with "
                        f"HTTP {resp.status_code} (not retried): {resp.text[:160]}",
                        RuntimeWarning, stacklevel=2)
                    self._clear_spool()
                    return
                resp.raise_for_status()
                self._clear_spool()
                return
            except Exception:
                if attempt + 1 < self.max_retries and self.backoff_base:
                    time.sleep(self.backoff_base * (2 ** attempt))

        # fail safe: requeue in memory (bounded) and persist to spool if configured
        with self._lock:
            self._buffer = combined + self._buffer
            del self._buffer[self._max_buffer:]
        if self._spool is not None:
            self._write_spool(combined)

    def flush(self) -> int:
        """Force-send buffered events; returns number still pending."""
        with self._lock:
            batch = self._buffer
            self._buffer = []
        if self.sink is not None:
            if batch:
                self.sink(batch)
            return 0
        if batch:
            self._post(batch)
        elif self._spool_path_exists():
            self._post([])
        return self.pending()

    def pending(self) -> int:
        with self._lock:
            return len(self._buffer)

    # --- convenience event builders -------------------------------------------------

    def event(self, kind: str, execution_external_id: str | None, payload: dict) -> dict:
        import uuid
        from datetime import datetime, timezone
        return {
            "kind": kind, "execution_external_id": execution_external_id,
            "event_id": uuid.uuid4().hex, "schema_version": "2",
            "ts": datetime.now(timezone.utc).isoformat(), "payload": payload,
        }

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        try:
            if self._client is not None and self._buffer:
                self.flush()
        finally:
            if self._client is not None:
                self._client.close()
