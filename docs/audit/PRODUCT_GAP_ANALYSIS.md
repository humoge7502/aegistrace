# AegisTrace — Product Gap Analysis

_Date: 2027-01-02 · Basis: repository docs (`docs/product/*`, `docs/business/*`, `ROADMAP.md`, `README.md`) + code/console review. No customer feedback exists; nothing here is customer-validated._

## Positioning (as documented, consistent with code)

- **Category**: AI execution integrity, runtime attestation and cryptographic evidence — not an LLM observability dashboard.
- **Core differentiators implemented**: expected-vs-observed baseline verification; causal provenance graph + blast radius + lineage; runtime detections (14 rules, observed-vs-inferred basis); compromise propagation (historical invalidations of outputs/certificates); Ed25519 + DSSE + in-toto certificates and offline `aegistrace-verify`; evidence bundles; key rotation/revocation; signed checkpoints; AI-assisted investigation summary (hardened, grounded, labelled).
- **ICP (documented)**: regulated / high-trust AI teams (fintech, AI infra, enterprise agent platforms) running multi-step AI agents with tool/MCP/RAG dependencies needing audit-grade evidence.

## Gaps

### P-001 (medium) — Enterprise identity features are API-only (no console UI)

- **Evidence**: `frontend/` auth supports password + OIDC; passkey enrolment/login, SAML metadata/ACS status, SCIM settings have no UI screens.
- **Impact**: sales/onboarding friction for enterprise buyers; admins cannot configure or test passkeys from the console.
- **Proposed**: add passkey management (enroll/list/delete + sign-in button), SAML/SCIM status panel in `/app/admin`.
- **Status**: OPEN — deferred (documented; console passkey flow is M-sized work).

### P-002 (medium) — No OTel/GenAI span ingestion (only SDK instrumentation)

- **Evidence**: `backend/app/observability/otel.py` exports only; `docs/integrations` say SDK wrappers required.
- **Impact**: OTel-instrumented AI systems cannot feed AegisTrace without SDK wrappers; competitive parity gap vs observability vendors.
- **Proposed**: optional OTLP trace receiver mapped to provenance events (`step.ended`, `component.observed`, `execution.started/finished`) with tenant auth. Size M-L.
- **Status**: OPEN — deferred.

### P-003 (low) — No public demo path from clean machine beyond compose quickstart

- **Evidence**: `docs/business/CUSTOMER_ONBOARDING_PACK.md`, `demo-guide.md` exist; `docker compose up` validated previously but not re-validated in this cycle.
- **Proposed**: re-validate compose stack from clean state in Stage F; record evidence.
- **Status**: OPEN — scheduled in plan.

### P-004 (low) — Live provider conformance suite absent (env-gated)

- **Evidence**: tests use fakes; `INTEGRATIONS.md` honest. No env-gated live smoke tests.
- **Proposed**: add env-gated `test_live_providers.py` that skips unless credentials set.
- **Status**: OPEN — P2.

### P-005 (low) — SDK versions drift (`0.10.1` in Python/TS SDKs vs backend `0.11.0`)

- **Proposed**: bump SDK versions + add `SDK_GUIDE` note; part of release hygiene.
- **Status**: OPEN — P2.

### P-006 (low) — External blockers for product completeness

1. **Live provider smoke tests** (card 007) — requires sandbox credentials.
2. **Independent pen test / SOC 2 / ISO** (card 008) — requires paid external engagement.
3. **Customer validation** — no real customers; no fabricated claims.

## What is NOT a gap (verified present)

- Offline verification CLI works without backend; certificates, bundles, checkpoints, release manifest all verifiable via `aegistrace-verify`.
- Console screens all load real backend data (no mock dashboards found in `frontend/app/app/*`).
- Honest limitations documented (`README.md`, `SECURITY.md`, `ROADMAP.md`, threat model).
