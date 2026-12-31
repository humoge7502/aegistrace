# Product Strategy — AegisTrace (v0.2, working hypothesis)

> Status: strategy hypothesis and positioning material. **No customer conversations,
> pilots, revenue or market validation have occurred.** Treat ICP/market statements as
> hypotheses to falsify with real users.

## 1. Problem

Organisations run AI agents, RAG pipelines and tool-using workflows whose outputs matter
(financial decisions, customer comms, code changes, access grants). When something goes
wrong, teams cannot answer basic questions with evidence:

1. What exactly executed — which model/version, prompts, retrieved documents, tools, MCP
   servers, dependencies?
2. Did it follow the approved workflow, or did something unexpected influence the output?
3. Was a component tampered with or compromised — and which historical outputs did it
   affect?
4. Can we prove the record wasn't altered after the fact, to an auditor or incident
   reviewer?

LLM observability tools record traces but usually don't verify expected-vs-observed
execution, don't propagate a component compromise to affected outputs/certificates, and
don't produce independently verifiable evidence. Generic SIEM/supply-chain tools don't
understand agent execution graphs.

## 2. Product thesis (differentiators, implemented in v0.2)

1. **Expected-vs-observed execution verification** — baselines pin sequence, allow-lists,
   component digests, prompt hashes; withheld evidence is itself a deviation.
2. **Causal provenance graph** — relational graph with observed STEP/PRODUCED edges and
   declared DEPENDS_ON edges; forward/backward traversal with per-hop confidence.
3. **Runtime detection engine** — 12 explainable, versioned rules with explicit
   basis (observed/inferred) and confidence; feedback loop; optional trust enforcement.
4. **Compromise propagation + blast radius** — confirmed vs possible exposure, temporal
   window, affected outputs/certificates/users, remediation, deterministic reports.
5. **Verifiable evidence** — Ed25519 in-toto certificates, per-tenant hash chains for raw
   events + audit, signed evidence bundles, offline `aegistrace-verify` CLI, key
   rotation/revocation.
6. **Cross-provider / cross-framework SDK** — OpenAI, Anthropic, Gemini, Azure OpenAI,
   Bedrock, Hugging Face, LiteLLM, LangChain, LlamaIndex, MCP, RAG, tools.

## 3. Ideal Customer Profile (hypothesis)

Organisations that run **important** AI workflows and answer to regulators, auditors,
customers or a security team:

- fintech / financial-services engineering teams shipping AI assistants and agents
  (model-risk management, DORA/EU AI Act/FCA-style audit expectations);
- AI infrastructure providers and agent-platform vendors who need trust features for
  their own customers;
- enterprise platform/security teams deploying internal RAG and tool-using agents;
- regulated healthcare/insurance operations (document-heavy RAG with audit needs).

Initial buyer: CISO / Head of AI Security / Head of Platform Engineering at a 100–2000
person company with an existing AI product and a compliance driver. Not yet validated.

## 4. Use cases (each backed by implemented capability)

| Use case | What AegisTrace does | Evidence in repo |
|---|---|---|
| Prove an agent ran the approved workflow | Baseline compare → TRUSTED/UNTRUSTED + certificate | demo, AttackBench |
| Detect prompt/tool/MCP/model anomalies at runtime | Detection rules with confidence/basis | DetectionBench |
| Respond to a compromised MCP server or dependency | Compromise → propagation → blast radius → investigation report | tests, console |
| Produce audit-ready evidence | Signed certificates, bundles, chain verification, offline CLI | test_evidence |
| Prove/deny data-exposure scope | Affected outputs/users window (confirmed vs possible) | impact tests |
| Third-party/regulator verification | `aegistrace-verify` with public key | SDK verify tests |

## 5. Positioning statement

> For security and platform teams running AI agents in regulated or high-trust
> environments, AegisTrace verifies that an AI execution followed its approved path,
> detects suspicious components at runtime, shows exactly which outputs a compromised
> component influenced, and produces evidence an auditor can verify offline — without
> trusting the dashboard.

## 6. Monetisation model (architectural, not activated)

Edition boundaries in `COMMERCIAL_EDITION.md` + `backend/app/core/entitlements.py`:
Community (self-host, full core capability, retention ≤365d, ≤50 keys), Professional
(730d retention, 500 keys, compliance-report ready), Enterprise (3650d, unlimited keys,
SSO/private deployment placeholders). Billing-ready metering exists (`usage_daily`,
`/api/v1/usage`). **No payment processing is wired and no price has been validated.**

Value metric candidates: events ingested/month, executions monitored, retention window,
number of tenant organisations. Pricing itself is an open hypothesis — see
`docs/business/PRICING_ARCHITECTURE.md`.

## 7. Go-to-market (untested)

- Open-source core (MIT) → developer adoption → paid enterprise features (governed
  retention, SSO, support, compliance reports).
- Design-partner pilots with 2–3 fintech/agent-platform teams under a written pilot plan
  (`docs/business/PILOT_GUIDE.md`), measurable success criteria, no fees at pilot stage.
- Content: the benchmark methodology, threat model and evidence model docs are the
  credibility surface — publish only with honest limitations.

## 8. What would falsify this strategy

- Teams don't own baselines/expected contracts (too much setup) → pivot to auto-derived
  baselines + drift-only verification.
- Buyers only want observability and won't pay for evidence/verification → narrow to
  compliance-driven verticals.
- Trace capture is already commoditised into platforms → win via independent evidence and
  cross-provider portability, or partner as an evidence layer.

## 9. Explicit non-claims

No customers, pilots, revenue, funding, partnerships, certifications, audits, or market
share exist. Nothing in this repository is a commitment to pricing or availability.
