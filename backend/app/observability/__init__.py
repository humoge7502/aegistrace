"""Optional observability helpers for AegisTrace.

The only public surface is the zero-dependency OTLP/HTTP JSON exporter used by
``backend.app.main`` when ``AEGISTRACE_OTEL_ENDPOINT`` is configured.
"""

from __future__ import annotations

from backend.app.observability.otel import OTelExporter

__all__ = ["OTelExporter"]
