# AegisTrace — Technical Product Brief

**One-liner:** Execution-integrity and evidence layer for AI systems — verifies that an AI
execution followed its approved path, detects suspicious components at runtime, shows which
outputs a compromise affected, and produces evidence an auditor can verify offline.

## The problem

Teams shipping AI agents, RAG pipelines and tool-using workflows cannot answer, with
evidence: *what ran, did it deviate from what was approved, what did a compromised component
affect, and can we prove the record is intact?* Observability tools record traces; they
don't verify expectations, propagate compromise, or produce verifiable evidence.

## What ships in v0.2 (all in this repository)

- **SDK** (`aegistrace` Python): `@trace`, sync/async steps, child runs, prompt pinning,
  hash-only content, integrations for OpenAI, Anthropic, Gemini, Azure OpenAI, Bedrock,
  Hugging Face, LiteLLM, LangChain, LlamaIndex, MCP, RAG, tools; retries/backoff, spool,
  sampling, offline verifier CLI.
- **Backend**: FastAPI + SQLAlchemy. Ingestion (sync or queued async with backpressure),
  causal graph (observed + declared edges), expected-vs-observed baseline comparison,
  explainable trust states, compromise propagation, blast-radius analysis, 12-rule detection
  engine with confidence/basis/feedback, investigations & reports, Ed25519 in-toto
  certificates, signing-key registry (rotate/revoke), per-tenant hash chains for raw events
  and audit, signed evidence bundles, retention + erasure workflows, usage metering,
  entitlements.
- **Console**: Next.js Security Centre, Investigations, Policy Centre (editor + revisions +
  simulator), Evidence Centre (keys, chain verify), Certificates, Executions/graph,
  Components, Incidents, AttackBench, Administration, Overview.

## Measured, with caveats

- 104 automated tests; AttackBench (deviation engine) 14 attacks + 3 benign → P/R 1.0;
  DetectionBench 12 attacks + 4 benign → P/R 1.0 (same-author fixtures; external review
  pending). Local single-node SQLite perf: ~190–250 events/s ingestion, ~200 ms propagation
  for 200 executions. See `BENCHMARK_METHODOLOGY.md`.
- **Not verified:** live provider calls (no credentials), Docker compose run (no daemon),
  PostgreSQL load testing, independent penetration test, compliance certification.

## Differentiation

| Common approach | What it gives | What AegisTrace adds |
|---|---|---|
| LLM observability | traces, cost, latency | expected-contract verification, trust states, compromise propagation, signed evidence |
| SBOM / dependency scanning | component inventory | runtime usage graph, execution-time digests, blast radius to outputs |
| Prompt guardrails | input/output filters | execution-path integrity, historical invalidation, offline-verifiable attestations |
| Logging/audit DB | records | tamper-evident hash chains + signatures + independent verification CLI |

## Commercial shape (hypothesis, not validated)

MIT open-source core; Professional/Enterprise plans raise retention/keys and reserve
administration features (SSO, compliance reports, private deployment). Billing-ready metering
exists; no payments, no customers, no revenue.

## Proof in one command

```bash
pip install -e ./backend -e ./sdk
python examples/enterprise_app.py     # SDK event summary, no server needed
python demo/killer_demo.py            # full server + SDK demo: trusted→compromise→propagation→recovery
pytest backend/tests -q               # 104 tests
```
