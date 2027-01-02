# AegisTrace — Architecture Gap Analysis

_Date: 2027-01-02 · Scope: backend bus/apps, SDKs, evidence layer, frontend, deployment_

Severity model: **critical** (can produce wrong security verdict or break evidence),
**high** (correctness or isolation breach likely), **medium** (fragile/wasteful),
**low** (cosmetic/maintainability).

## AG-001 (high) — Failed model/tool calls were invisible in observed execution paths

- **Location**: `sdk/aegistrace/integrations/{openai,anthropic,litellm,azure_openai,bedrock,gemini,huggingface,mcp}.py`
- **Evidence**: Baseline eval (`scratch/eval_failure_telemetry.py` at audit start) showed
  `openai.sync_failure: steps=0`, `anthropic.sync_failure: steps=0`, `mcp.sync_failure: steps=0`.
- **Root cause**: wrappers recorded steps only after `original(...)` returned; an exception
  bypassed `record_step`.
- **Fix**: shared `sdk/aegistrace/integrations/_failures.py::record_failure` records
  `error_type`, `error_hash` (SHA-256, message never stored), `failed: true`, then re-raises
  unchanged. Wired into every provider/tool wrapper (sync + async).
- **Regression test**: `backend/tests/test_sdk_failure_telemetry.py` (6 tests, all pass).
- **Owner**: Agent 8/9 (SDK). **Dependencies**: none. **Status**: fixed on branch
  `fix/sdk-failure-telemetry` (`15e4751`), pending merge.

## AG-002 (medium) — AI-summary prompt included free-text investigator notes/description

- **Location**: `backend/app/investigations/ai.py` (pre-`1eb3baa`)
- **Evidence**: `test_ai_summary_prompt_injection_in_notes_is_withheld`
- **Fix**: `_strip_free_text` removes note timeline entries, `investigation.notes` and
  `description` from the model prompt; notes passed as count + SHA-256 digests only;
  `<evidence_json>` framing added; output contract check + truncation cap (20 000 chars);
  per-tenant rate limit; endpoint sanitisation; server-side + client-side staleness flags.
- **Status**: fixed in `1eb3baa` + `82c36d6` (on `main`, ahead of `origin/main` by 1).

## AG-003 (medium) — Stale AI summary rendered as live after report/notes changed

- **Location**: `frontend/components/InvestigationDetailClient.tsx`, `backend/app/investigations/service.py`
- **Evidence**: client `aiSummaryStale()` + server `mark_ai_summary_stale()` + `_detail` computes `stale`; 3 new tests in `test_ai_summary.py`.
- **Status**: fixed in `1eb3baa` + `82c36d6`.

## AG-004 (medium) — Shared LangChain callback handler clobbered pending state

- **Location**: `sdk/aegistrace/integrations/langchain.py`
- **Fix**: per-handler LIFO stacks.
- **Status**: fixed in `1eb3baa`.

## AG-005 (medium) — No agent-trace ingestion path for OpenTelemetry GenAI/LLM spans

- **Location**: `backend/app/observability/otel.py` (export only); no ingestion/import of OTel traces as provenance events.
- **Impact**: teams instrumenting with OTel GenAI semantic conventions cannot feed AegisTrace automatically; only the AegisTrace SDK wrappers produce model/tool steps.
- **Update (2027-01-02 evening)**: implemented opt-in `POST /api/v1/ingest/otlp/v1/traces` (`AEGISTRACE_OTEL_INGEST_ENABLED=true`, `backend/app/collect/otlp.py`): maps GenAI/MCP/tool/retrieval spans to one execution per trace, hashed content-like attributes, bounded; 4 tests (`test_otlp_ingest.py`). Limitations: no gRPC/protobuf OTLP, structural provenance only.
- **Status**: CLOSED (HTTP JSON receiver + tests).

## AG-006 (low) — Duplicate AI-summary disclaimer (stored text + UI footer)

- **Location**: `backend/app/investigations/ai.py` (`DISCLAIMER` inside response) and `frontend/components/InvestigationDetailClient.tsx:307`
- **Update (2027-01-02 evening)**: verified false positive — the UI renders the single `aiSummary.disclaimer` field from the response; there is no duplicated disclaimer text.
- **Status**: CLOSED (not an issue).

## AG-007 (low) — SDK version string lags backend (`sdk/aegistrace/__init__.py` = `0.10.1`, `sdk-ts` VERSION = `0.10.1`)

- **Evidence**: `sdk/aegistrace/__init__.py:44`, `sdk-ts/index.js:37` vs `backend/app/main.py` `VERSION = "0.11.0"`.
- **Impact**: packaging/version drift; PyPI/ npm publish would advertise wrong version.
- **Proposed**: single source or automated bump in release script; fix to `0.11.0` (or `0.11.1` on next release).
- **Status**: open.

## AG-008 (low) — No canonical cross-language golden vector test between Python and TypeScript SDKs

- **Location**: `sdk/aegistrace/redaction.py` vs `sdk-ts/src/redaction.js`; tests exist independently.
- **Impact**: divergence risk in `canonical_json` / `hash_content` would break server-side fingerprint matching.
- **Proposed**: shared golden JSON fixture (keys ordering, unicode, floats) hashed by both SDKs and compared in CI.
- **Status**: open (add to Stage C).

## AG-009 (low) — WebAuthn/SAML/SCIM have no console UI

- **Location**: `frontend/` — auth pages only support password + OIDC start/callback.
- **Impact**: enterprise features are API-only.
- **Proposed**: passkey enrolment section on `/app/admin` or account page; SAML/SCIM status in admin.
- **Status**: open (deferred, documented).

## AG-010 (low) — `ExternalKeySigner` has no shipped KMS/HSM adapter

- **Location**: `backend/app/evidence/signer.py`
- **Impact**: boundary only; operators must supply `sign_fn`.
- **Proposed**: keep boundary; document example adapter; no cloud SDK bundled (honest).
- **Status**: open (documented in `OPERATIONS.md`).
