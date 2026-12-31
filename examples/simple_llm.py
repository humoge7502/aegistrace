"""Example 1 — simple LLM application with an instrumented chat client.

The client below mimics the OpenAI SDK surface (`client.chat.completions.create`)
with a deterministic local fixture so the example runs without credentials. In a
real app pass your `OpenAI()` (or `AsyncOpenAI()`) client to `at_openai.instrument`.
"""

from __future__ import annotations

import aegistrace
from aegistrace.integrations import openai as at_openai
from _harness import setup, summarize


class _Usage:
    prompt_tokens = 42
    completion_tokens = 17


class _Completion:
    usage = _Usage()
    id = "chatcmpl-fixture-1"


class _Completions:
    def create(self, **kwargs):
        return _Completion()


class FixtureOpenAIClient:
    def __init__(self):
        self.chat = type("Chat", (), {"completions": _Completions()})()


client = FixtureOpenAIClient()
at_openai.instrument(client)


@aegistrace.trace
def answer_question(question: str) -> str:
    aegistrace.pin_prompt("system", "You are a concise support assistant.")
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": "You are a concise support assistant."},
                  {"role": "user", "content": question}],
    )
    return f"answer for: {question} (completion {resp.id})"


def main() -> None:
    _, sink = setup("simple-llm-example")
    out = answer_question("What is the refund window?")
    print(out)
    summarize(sink, "simple_llm.py")


if __name__ == "__main__":
    main()
