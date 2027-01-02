"""LangChain integration — callback handler (no langchain dependency required).

Usage:
    handler = AegisTraceCallbackHandler()
    chain.invoke(..., config={"callbacks": [handler]})
    # or: llm = ChatOpenAI(..., callbacks=[handler])

Implements the duck-typed LangChain callback surface: on_llm_start/end/error,
on_tool_start/end/error, on_retriever_start/end/error. Records model, tool and
retrieval steps with hashed content only. Stub-verified; real LangChain runs are
UNVERIFIED until exercised with the installed framework.
"""

from __future__ import annotations

from aegistrace.context import current_run
from aegistrace.redaction import document_refs, hash_content


class AegisTraceCallbackHandler:
    def __init__(self, provider: str = "langchain") -> None:
        self.provider = provider
        # Per-handler stacks: nested/concurrent invocations on a shared handler must not
        # overwrite each other's pending state (agent-architecture-audit: hidden shared state).
        self._llm: list[dict] = []
        self._tool: list[dict] = []
        self._retriever: list[dict] = []

    # --- LLM ------------------------------------------------------------------

    def on_llm_start(self, serialized: dict | None = None, prompts: list | None = None,
                     **kwargs) -> None:
        serialized = serialized or {}
        kw = serialized.get("kwargs") or {}
        model = kw.get("model_name") or kw.get("model") or serialized.get("name") or "unknown"
        self._llm.append({
            "model": str(model),
            "meta": {"provider": self.provider, "prompt_hash": hash_content(prompts or []),
                     "prompt_count": len(prompts or [])},
        })

    def on_llm_end(self, response=None, **kwargs) -> None:
        run = current_run()
        pending = self._llm.pop() if self._llm else None
        if run is None or pending is None or run.finished:
            return
        meta = dict(pending["meta"])
        usage = None
        try:
            usage = (response.generations[0][0].generation_info or {}).get("usage")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - provider response shapes vary
            usage = None
        if isinstance(usage, dict):
            meta["usage"] = usage
        run.record_step("model", f"{self.provider}/{pending['model']}", meta=meta)

    def on_llm_error(self, error: BaseException, **kwargs) -> None:
        run = current_run()
        pending = self._llm.pop() if self._llm else None
        if run is None or pending is None or run.finished:
            return
        run.record_step("model", f"{self.provider}/{pending['model']}",
                        meta={"provider": self.provider, "error_type": type(error).__name__,
                              "error_hash": hash_content(str(error))})

    # --- tools ------------------------------------------------------------------

    def on_tool_start(self, serialized: dict | None = None, input_str: str | None = None,
                      **kwargs) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "unknown"
        self._tool.append({"name": name, "meta": {"args_hash": hash_content(input_str or "")}})

    def on_tool_end(self, output=None, **kwargs) -> None:
        run = current_run()
        pending = self._tool.pop() if self._tool else None
        if run is None or pending is None or run.finished:
            return
        meta = dict(pending["meta"])
        meta["output_hash"] = hash_content(output if isinstance(output, (str, dict, list)) else str(output))
        run.record_step("tool", f"tool:{pending['name']}", meta=meta)

    def on_tool_error(self, error: BaseException, **kwargs) -> None:
        run = current_run()
        pending = self._tool.pop() if self._tool else None
        if run is None or pending is None or run.finished:
            return
        run.record_step("tool", f"tool:{pending['name']}",
                        meta={"error_type": type(error).__name__})

    # --- retrievers ---------------------------------------------------------------

    def on_retriever_start(self, serialized: dict | None = None, query: str | None = None,
                           **kwargs) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "retriever"
        self._retriever.append({"name": name, "query_hash": hash_content(query or "")})

    def on_retriever_end(self, documents=None, **kwargs) -> None:
        run = current_run()
        pending = self._retriever.pop() if self._retriever else None
        if run is None or pending is None or run.finished:
            return
        docs = documents or []
        refs = document_refs([getattr(d, "page_content", str(d)) for d in docs])
        run.record_step("retrieval", f"retriever:{pending['name']}",
                        meta={"query_hash": pending["query_hash"], "documents": refs,
                              "document_count": len(refs)})

    def on_retriever_error(self, error: BaseException, **kwargs) -> None:
        run = current_run()
        pending = self._retriever.pop() if self._retriever else None
        if run is None or pending is None or run.finished:
            return
        run.record_step("retrieval", f"retriever:{pending['name']}",
                        meta={"error_type": type(error).__name__})
