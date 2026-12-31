"""Example 2 — RAG application: retrieval provenance + embedding model + model call."""

from __future__ import annotations

import aegistrace
from aegistrace.integrations import rag as at_rag
from _harness import setup, summarize

KB = [
    {"id": "policy-refunds", "text": "Refunds are available within 30 days of purchase."},
    {"id": "policy-shipping", "text": "Standard shipping takes 3-5 business days."},
]


def retrieve(query: str) -> list[dict]:
    """Deterministic local 'retriever' fixture."""
    words = set(query.lower().split())
    hits = [d for d in KB if words & set(d["text"].lower().split())]
    return hits or KB[:1]


@aegistrace.trace
def rag_answer(question: str) -> str:
    aegistrace.pin_prompt("system", "Answer only from the retrieved policy documents.")
    docs = retrieve(question)
    refs = at_rag.record_retrieval("kb://policies", docs, embedding_model="text-embed-3-small")
    with aegistrace.step("model", "demo-rag-model", version="1.0", meta={"provider": "fixture"}) as s:
        s.record_documents(docs)
    return f"Based on {len(refs)} document(s): {docs[0]['text']}"


def main() -> None:
    _, sink = setup("rag-example")
    print(rag_answer("What is the refund policy?"))
    summarize(sink, "rag_app.py")
    # documents are hashed — raw text never leaves the process by default
    assert sink is None or all("Refunds are available" not in str(e) for e in sink.events)


if __name__ == "__main__":
    main()
