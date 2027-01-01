"""LlamaIndex integration — callback handler (no llama_index dependency required).

Usage:
    from llama_index.core import Settings
    Settings.callback_manager.add_handler(AegisTraceLlamaIndexHandler())

Implements the duck-typed on_event_start/on_event_end surface. Maps LLM, TOOL
and RETRIEVE/RETRIEVAL event types to model/tool/retrieval steps. Stub-verified;
real LlamaIndex runs are UNVERIFIED until exercised with the installed framework.
"""

from __future__ import annotations

from aegistrace.context import current_run
from aegistrace.redaction import document_refs, hash_content


class AegisTraceLlamaIndexHandler:
    def __init__(self, provider: str = "llama_index") -> None:
        self.provider = provider
        self._pending: dict[str, dict] = {}

    @staticmethod
    def _kind(event_type: str) -> str | None:
        et = (event_type or "").upper()
        if "LLM" in et or "CHAT" in et or "COMPLETION" in et:
            return "model"
        if "TOOL" in et or "FUNCTION" in et:
            return "tool"
        if "RETRIEV" in et:
            return "retrieval"
        return None

    def on_event_start(self, event_type: str, payload: dict | None = None,
                       event_id: str = "", parent_id: str = "", **kwargs) -> None:
        kind = self._kind(event_type)
        if kind is None:
            return
        payload = payload or {}
        info: dict = {"kind": kind, "payload": payload}
        if kind == "model":
            model = str(payload.get("model_name") or payload.get("model") or "unknown")
            info["target"] = f"{self.provider}/{model}"
            info["meta"] = {"provider": self.provider,
                            "prompt_hash": hash_content(payload.get("prompt") or payload.get("messages"))}
        elif kind == "tool":
            info["target"] = f"tool:{payload.get('tool_name') or payload.get('name') or 'unknown'}"
            info["meta"] = {"args_hash": hash_content(payload.get("tool_kwargs") or payload.get("args") or "")}
        else:
            name = payload.get("query_str") or payload.get("query") or ""
            info["target"] = f"index:{payload.get('index_id') or payload.get('retriever') or 'default'}"
            info["meta"] = {"query_hash": hash_content(name)}
        self._pending[event_id or f"{kind}:{info['target']}"] = info

    def on_event_end(self, event_type: str, payload: dict | None = None,
                     event_id: str = "", **kwargs) -> None:
        key = event_id or f"{self._kind(event_type)}:end"
        info = self._pending.pop(key, None)
        if info is None:
            # match by kind prefix if event_id was absent on start
            kind = self._kind(event_type)
            for k in list(self._pending):
                if self._pending[k]["kind"] == kind:
                    info = self._pending.pop(k)
                    break
        run = current_run()
        if info is None or run is None or run.finished:
            return
        payload = payload or {}
        meta = dict(info.get("meta") or {})
        if info["kind"] == "retrieval":
            nodes = payload.get("nodes") or payload.get("documents") or []
            texts = [getattr(n, "text", getattr(n, "node", n)) for n in nodes]
            meta["documents"] = document_refs([str(t)[:2000] for t in texts])
            meta["document_count"] = len(texts)
        if info["kind"] == "model":
            meta["response_hash"] = hash_content(str(payload.get("response") or payload.get("output") or ""))
        exc = kwargs.get("exception") or payload.get("exception")
        if isinstance(exc, type):
            exc = exc()
        if exc is not None:
            meta["error_type"] = type(exc).__name__
            meta["error_hash"] = hash_content(str(exc))
        elif kwargs.get("error"):
            meta["error_type"] = str(kwargs["error"])
        run.record_step(info["kind"], info["target"], meta=meta)
