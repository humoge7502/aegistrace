# AegisTrace — Competitive Analysis (market research only; no fabricated data)

_Date: 2027-01-02 · Basis: public product positioning knowledge and repository capabilities. Not validated against live competitor pricing/features; verify before external use._

## Category landscape (publicly known players)

| Category | Examples | Typical capability | Gap AegisTrace targets |
|---|---|---|---|
| LLM observability | Langfuse, Arize Phoenix, LangSmith, Helicone | Traces, prompts, evals, cost | They record what happened; they do not independently verify expected-vs-observed execution or issue offline-verifiable evidence |
| AI security / runtime guardrails | Lakera, Robust Intelligence, Protect AI, HiddenLayer | Model scanning, prompt/response guardrails, runtime monitoring | Few bind causal provenance to cryptographic execution evidence and blast-radius historical invalidation |
| AI governance / compliance | Credo AI, Holistic AI | Policy, inventory, assessments | Assessment artifacts, not runtime cryptographic evidence |
| Supply-chain / attestation | Sigstore/cosign, in-toto, SLSA | Artifact signing/attestation | Not AI execution-specific (model/prompt/MCP/tool provenance, trust propagation) |
| Agent identity/auth | OAuth/MCP authz, agent identity vendors | Authn/authz for agents | Adjacent; AegisTrace is an evidence/verification layer across providers |

## AegisTrace's differentiated combination (implemented, verifiable in code)

1. **Expected-vs-observed execution contracts** (baselines: sequence/allowed-set/policy-only, digest/prompt checks) — beyond passive tracing.
2. **Causal provenance graph** + blast radius + lineage + compromise propagation to historical outputs/certificates.
3. **Runtime detections** (14 rules, observed-vs-inferred basis, versioned) integrated with policy and trust state.
4. **Offline-verifiable evidence**: Ed25519 + canonical JSON + DSSE + in-toto certificates, evidence bundles, signed chain-head checkpoints, `aegistrace-verify` CLI without backend.
5. **Enterprise identity/governance**: RBAC, sessions, TOTP MFA (encrypted at rest), OIDC, WebAuthn passkeys, SAML 2.0, SCIM 2.0, two-person approvals, audit hash chain, erasure log, retention.
6. **Cross-framework SDKs**: Python + TypeScript, 12 provider/framework integrations, failure telemetry now complete.

## Positioning recommendation (honest, not validated)

- **Initial ICP**: security/platform engineering teams in regulated or high-trust organisations running multi-step AI agents (tool/MCP/RAG) that need audit-defensible evidence. Buyer: CISO / Head of AI Security / Platform Security; Developer champion: AI platform engineer.
- **Urgent problem**: "we cannot prove what actually executed, what influenced an output, or which past outputs a compromised tool/MCP/model affected."
- **Adoption**: open-source (MIT) SDK + self-hostable stack; enterprise conversion via SSO/SCIM, approvals, compliance reports, retention.
- **Not yet proven**: customer demand, willingness to pay, pricing. No customer interviews, revenue, or partnerships exist. `docs/business/*` documents the plan; this file makes no fabricated claims.
