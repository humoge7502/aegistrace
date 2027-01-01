"""Minimal in-process metrics (Prometheus text exposition).

Single-instance counters — sufficient for local runs and tests; production
deployments can export via OpenTelemetry (optional extra).
"""

from __future__ import annotations

import threading
from typing import TypedDict


class MetricsSnapshot(TypedDict):
    """Read-only view returned by :meth:`Metrics.snapshot`."""

    counters: dict[str, float]
    durations: dict[str, dict[str, float]]  # bucket -> {"count", "p50_ms", "p95_ms"}


class Metrics:
    def __init__(self) -> None:
        self._counters: dict[str, float] = {}
        self._durations: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def bump(self, name: str, by: float = 1.0) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0.0) + by

    def observe_duration(self, status_code: int, duration_ms: float) -> None:
        # group by status class (2xx/4xx/5xx) so cardinality stays bounded
        cls = f"{status_code // 100}xx"
        bucket = f"http_duration_ms_{cls}"
        with self._lock:
            samples = self._durations.setdefault(bucket, [])
            samples.append(float(duration_ms))
            # keep bounded memory: retain last 512 samples per status class
            if len(samples) > 512:
                del samples[: len(samples) - 512]

    def render(self) -> str:
        with self._lock:
            lines = []
            for name in sorted(self._counters):
                value = self._counters[name]
                lines.append(f"# TYPE {name} counter")
                lines.append(f"{name} {value}")
            for name in sorted(self._durations):
                samples = sorted(self._durations[name])
                if not samples:
                    continue
                count = len(samples)
                p50 = samples[count // 2]
                p95 = samples[min(count - 1, int(count * 0.95))]
                lines.append(f"# TYPE {name}_p50_ms gauge")
                lines.append(f"{name}_p50_ms {p50:.2f}")
                lines.append(f"# TYPE {name}_p95_ms gauge")
                lines.append(f"{name}_p95_ms {p95:.2f}")
            return "\n".join(lines) + "\n"

    def snapshot(self) -> MetricsSnapshot:
        """Thread-safe, read-only copy of the current state (used by the OTel exporter).

        ``counters`` maps counter name -> value; ``durations`` maps a status-class bucket
        (e.g. ``http_duration_ms_2xx``) to its sample ``count`` and ``p50_ms`` / ``p95_ms``
        percentiles computed with the same definitions as :meth:`render`. Later writes to
        the metrics never mutate a previously returned snapshot.
        """
        with self._lock:
            counters = dict(self._counters)
            samples_by_bucket = {name: sorted(v) for name, v in self._durations.items() if v}
        durations: dict[str, dict[str, float]] = {}
        for bucket, samples in samples_by_bucket.items():
            count = len(samples)
            durations[bucket] = {
                "count": float(count),
                "p50_ms": samples[count // 2],
                "p95_ms": samples[min(count - 1, int(count * 0.95))],
            }
        return {"counters": counters, "durations": durations}
