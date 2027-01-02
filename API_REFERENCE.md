# AegisTrace API Reference (v1, v0.11.0)

Base URL: `http://<host>:8420`. All `/api/v1/*` endpoints (except `/keys/public`) require
`X-API-Key: at_...` (or `Authorization: Bearer at_...`).

**Roles** — `admin` > `operator` > `agent` (ingest-only) and `viewer` (read-only):
- read endpoints: admin, operator, viewer
- ingest endpoints: admin, operator, agent
- mutate endpoints (baselines, component trust, incidents, notes, investigations, feedback, AI summary): admin, operator
- admin endpoints (policies, API keys, org, plan, keys rotate/revoke, audit, retention, erasure, approvals): admin

OpenAPI schema is served at `/openapi.json` and Swagger UI at `/docs`.

## Ingestion

| Method | Path | Roles | Description |
|---|---|---|---|
| POST | `/api/v1/events/batch` | ingest | Body `{events:[{kind, execution_external_id, event_id?, schema_version?, ts?, payload}]}` (`1..1000` events). Query `on_error=strict\|continue` (default strict → 422 on first bad event; continue → per-event savepoint isolation, returns `accepted/rejected/errors/results`). Query `sync=1` bypasses the async queue. When `AEGISTRACE_INGEST_ASYNC=true` returns **202** `{queued:true, job_id}`; **503** + `Retry-After` when the queue is full. |
| GET | `/api/v1/ingest/jobs/{job_id}` | admin, operator, agent | Async job status: `queued\|processing\|done\|failed`, attempts, result/error, timestamps. |
| POST | `/api/v1/ingest/otlp/v1/traces` | ingest | Optional OTLP/HTTP JSON trace receiver (v0.11.1, requires `AEGISTRACE_OTEL_INGEST_ENABLED=true`, 404 otherwise). Maps GenAI/MCP/tool/retrieval spans to `execution.started`/`step.ended`/`execution.finished`; returns `{partialSuccess, accepted, mapped}`. |

Event kinds: `execution.started`, `execution.finished`, `step.started`, `step.ended`,
`component.observed`, `component.dependency`, `output.produced`, `prompt.pinned`.
`execution.started` payload: `agent_ref`, `agent_version?`, `environment?`, `project?`,
`trace_id?`, `parent_execution_id?`, `rerun_of?`, `user_ref?`. Timestamps more than
`AEGISTRACE_EVENT_TIMESTAMP_SKEW_SECONDS` (300s) in the future are rejected.

## Baselines (expected execution contract)

| Method | Path | Roles | Description |
|---|---|---|---|
| POST | `/api/v1/baselines` | admin, operator | Body: `agent_ref`, `agent_version?`, `environment?`, `mode` (`sequence\|allowed_set\|policy_only`), `steps[]` (`seq,kind,target,digest?,version?`), `allowed{}`, `component_digests{}`, `prompt_hashes{}`, `allowed_destinations[]`, `document_hashes[]`. |
| GET | `/api/v1/baselines` | read | List active/inactive baselines with documents. |

## Executions

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/executions` | read | Filters: `limit` (≤200), `offset`, `agent_ref`, `trust_state`, `status`, `environment`, `project`. Ordered newest first, no steps. |
| GET | `/api/v1/executions/{id_or_external_id}` | read | Full execution incl. steps, fingerprint, meta. |
| GET | `/api/v1/executions/{id}/passport` | read | AI Execution Passport: components (digest expected/observed, trust), outputs, trust decisions, integrity events, detections, certificate (with statement). |
| GET | `/api/v1/executions/{id}/graph` | read | Nodes/edges for the execution graph + deviating component flags. |
| GET | `/api/v1/executions/{id}/lineage` | read | Reverse provenance: components, baseline, outputs, trust decisions. |
| GET | `/api/v1/executions/{id}/evidence` | read | Signed, self-contained evidence bundle for offline verification. |
| DELETE | `/api/v1/executions/{id}` | admin | Irreversible erasure (GDPR/DPDP request). Query `reason=`. Records an erasure-log entry so hash-chain verification accepts the gap; audited. |

## Graph, components, impact

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/graph/traverse` | read | `node_kind=component\|execution\|output`, `node_id=<uuid>`, `direction=forward\|backward`, `max_depth≤10`. Returns nodes with per-hop `confidence` (STEP/PRODUCED=1.0, DEPENDS_ON=0.8/hop) and `basis` (`observed_causal_edge` vs `declared_dependency`). |
| GET | `/api/v1/components` | read | Optional `kind`, `limit≤1000`. |
| GET | `/api/v1/components/{id}/impact` | read | Live "what depends on this component" view (executions/outputs/certificates). |
| GET | `/api/v1/impact/components/{id}` | read | Blast-radius analysis: confirmed vs possible exposure, dependent components, exposure window, outputs, certificates, affected users, remediation, report text. Query `since`/`until` ISO-8601. |
| POST | `/api/v1/components/{id}/trust` | admin, operator | `{state: COMPROMISED\|TRUSTED, reason, new_digest?, compromised_since?}`. COMPROMISED propagates (executions→outputs→certificates→incident); TRUSTED = recovery (re-execution required to re-certify). Audited. |

## Integrity events, incidents, certificates

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/integrity-events` | read | Latest deviations (`limit≤500`). |
| GET | `/api/v1/incidents` | read | Incidents with evidence (affected executions/outputs/certificates). |
| POST | `/api/v1/incidents/{id}/actions` | admin, operator | `{action: contain\|recover\|resolve\|rerun_note, reason, new_digest?}`. |
| GET | `/api/v1/certificates` | read | List certificates (serial, status, key_id, signature, ...). |
| GET | `/api/v1/certificates/{serial}` | read | Certificate incl. in-toto statement; `dsse_envelope` when the DSSE signature is present. |
| POST | `/api/v1/certificates/{serial}/verify` | read | `{valid, reason, status, statement, dsse_envelope}` — canonical signature + DSSE (PAE) signature when recorded + registry-key revocation status + subject fingerprint match. |

## Detections (Security Centre)

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/detections` | read | Filters: `severity`, `status`, `category`, `rule_id`, `execution_id` (uuid or external id), `limit≤500`, `offset`. |
| GET | `/api/v1/detections/summary` | read | Totals by severity/status/category, open count. |
| GET | `/api/v1/detections/{id}` | read | Single detection with evidence. |
| POST | `/api/v1/detections/{id}/feedback` | admin, operator | `{status: acknowledged\|false_positive\|resolved\|open, note}`. Stored on the detection + audited. |
| GET | `/api/v1/security/summary` | read | Detection summary + open incidents + recent detections. |

## Policies

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/policies` | read | Policies + effective rules. |
| PUT | `/api/v1/policies/{id}` | admin | Body = rules object. Validated keys: `critical/high/medium/low/no_baseline` (UNTRUSTED\|DEGRADED\|UNKNOWN), `quarantine_outputs`, `certify_trusted`, `compromised_propagation` (all_history\|from_compromise_time), `enforce_detections` (bool), `detection_min_confidence` (0..1). Creates a PolicyRevision. |
| GET | `/api/v1/policies/{id}/revisions` | read | Revision history (newest first). |
| POST | `/api/v1/policies/{id}/test` | read | Dry-run: `{deviations:[{severity}], detections:[{severity,confidence}], has_baseline, has_steps}` → `{resulting_state, worst_severity, reason, enforced_detections, quarantine_outputs, would_certify}`. |

## Evidence & signing keys

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/keys/public` | *(none)* | Public verification keys (non-revoked). |
| GET | `/api/v1/keys` | read | Full registry incl. retired/revoked metadata and public PEMs. |
| POST | `/api/v1/keys/rotate` | admin | Retire active key, generate + activate new Ed25519 key. Old certificates keep verifying. Audited. |
| POST | `/api/v1/keys/{key_id}/revoke` | admin | Body `{reason}`. Only non-active keys; certificates signed by it stop verifying. Audited. |
| GET | `/api/v1/evidence/chain/verify` | read | Verify raw-event + audit hash chains (`valid`, checked, floor/head seq, errors). |
| GET | `/api/v1/evidence/chain/verify-full` | read | Chain verification plus current signing-key registry status (`signing_keys`). |
| GET | `/api/v1/evidence/chain/checkpoint` | read | Signed checkpoint of the tenant's chain heads: in-toto Statement v1 (`…/attestations/chain-checkpoint/v1`) + DSSE envelope. Capture with `scripts/anchor_checkpoints.py capture`, verify offline with `anchor_checkpoints.py verify --public-key <pem>` or `aegistrace-verify dsse`. |
| GET | `/api/v1/audit/verify` | admin | Verify audit chain only. |

## Investigations

| Method | Path | Roles | Description |
|---|---|---|---|
| POST | `/api/v1/investigations` | admin, operator | `{title, description?, severity?, root_component_id?}`. |
| GET | `/api/v1/investigations` | read | List with note counts. |
| GET | `/api/v1/investigations/{id}` | read | Detail incl. notes + stored report. |
| PATCH | `/api/v1/investigations/{id}` | admin, operator | `{status?, description?, severity?}`; resolving stamps `resolved_at`. |
| POST | `/api/v1/investigations/{id}/notes` | admin, operator | `{body}`. |
| GET | `/api/v1/investigations/{id}/timeline` | read | Merged notes, exposure, detections, outputs, certificates, incidents. |
| POST | `/api/v1/investigations/{ident}/report` | read | Build/return deterministic report (stored on the investigation). |
| POST | `/api/v1/investigations/{ident}/ai-summary` | admin, operator | Optional AI-generated interpretation of the stored report. **409** unless `AEGISTRACE_AI_SUMMARY_ENDPOINT` + API key are configured; **502** on provider failure. Returns `{ai_generated: true, model, summary, evidence_refs, disclaimer, ...}` and stores it in `investigation.ai_summary` (audited). |

## Reports & inventory (v0.3)

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/reports/compliance?days=&format=json\|markdown` | read | Self-attested compliance report over stored telemetry. Requires `compliance_reports` entitlement (professional/enterprise; **402** on community). Includes usage totals, executions by trust state, detections, incidents, investigations, certificates, signing-key registry, chain verification, capabilities, limitations, disclaimer. |
| GET | `/api/v1/projects` | read | Executions grouped by (project, environment): count, trust-state breakdown, last seen. |
| GET | `/api/v1/inventory` | read | AI component inventory for the tenant (`kind`, `name`, `version`, digests, trust state). |
| GET | `/api/v1/inventory/cyclonedx` | read | CycloneDX 1.5 export of the inventory (ML-BOM-style; typed components, SHA-256 hashes, `aegistrace:*` properties). |
| GET | `/api/v1/usage/export?days=` | read | Daily usage counters as CSV attachment. |

## Approvals (two-person control, v0.3)

| Method | Path | Roles | Description |
|---|---|---|---|
| POST | `/api/v1/approvals` | admin | Create (or reuse pending) approval request `{kind, payload, reason}`. Kinds: `execution.erase`, `key.revoke`, `key.rotate`, `signing_key.revoke`, `signing_key.rotate`, `policy.update`, `retention.run`. |
| GET | `/api/v1/approvals?status=` | admin | List approval requests (pending/approved/rejected/consumed). |
| GET | `/api/v1/approvals/{id}` | admin | Single request with payload hash and decision metadata. |
| POST | `/api/v1/approvals/{id}/decide` | admin | `{approve: bool, note}`. The requesting key cannot decide its own request (422); decided requests cannot be changed. |

**Enforcement:** when `require_approvals` is effective for the tenant, guarded endpoints
(above kinds) execute directly only when called with `?approval_id=<approved-id>` matching
the exact canonical payload hash; otherwise they return **202** with
`detail: {approval_required: true, approval_id, kind, payload_hash}`. Approved ids are
single-use (CONSUMED).

## Identity: users, sessions, SSO (v0.4)

| Method | Path | Roles | Description |
|---|---|---|---|
| POST | `/api/v1/users` | admin | Create a console user `{email, name?, role: admin\|operator\|viewer, password?}`; omitted password → generated and returned once as `initial_password`. Duplicate email → 409. |
| GET | `/api/v1/users` | admin | List tenant users (never password hashes). |
| PATCH | `/api/v1/users/{id}` | admin | `{name?, role?, status?}`; cannot demote/disable the last active admin user (422); cannot disable your own account (422); disabling revokes sessions. |
| POST | `/api/v1/users/{id}/password` | admin | `{password?}` reset; returns `initial_password` when generated; revokes the user's sessions. |
| POST | `/api/v1/auth/login` | public | `{email, password, totp_code?, recovery_code?}` (a TOTP code is single-use: replaying the same 30 s step is rejected) → `{session_token: ats_…, expires_at, user, tenant_id}`. Generic 401 for unknown/wrong/disabled; after a correct password on an MFA-enabled account without a code → 401 `{"detail":"totp_required"}`; wrong TOTP/recovery code → generic 401; **423** locked (correct password, account locked after repeated failures); 429 when the per-IP login limiter trips. |
| POST | `/api/v1/auth/logout` | auth | Revokes the calling session (API-key callers: `revoked: false`). |
| GET | `/api/v1/auth/me` | auth | Current auth type, role, user id / session id, session expiry, `mfa_enabled`, `mfa_pending`. |
| GET | `/api/v1/auth/sessions?user_id=` | admin | Active (unrevoked, unexpired) sessions for the tenant. |
| DELETE | `/api/v1/auth/sessions/{id}` | admin | Revoke one session. |
| POST | `/api/v1/auth/me/password` | session | `{current_password, new_password}` — self-service change; revokes other sessions. |
| POST | `/api/v1/auth/me/mfa/enroll` | session | Start TOTP enrollment → `{secret, otpauth_uri, digits: 6, period: 30}` (secret shown once). 409 when MFA is already enabled. |
| POST | `/api/v1/auth/me/mfa/activate` | session | `{code}` → `{enabled: true, recovery_codes: [8]}` (shown once; stored as hashes). 400 invalid code; 409 not enrolled / already enabled. |
| POST | `/api/v1/auth/me/mfa/disable` | session | `{password, code?}` → `{enabled: false}`; 400 on wrong password/code. |
| POST | `/api/v1/users/{id}/mfa-reset` | admin | Lost-device recovery: clears TOTP + recovery codes, lifts lockout, revokes sessions; audited `user.mfa_reset`. Approval-guarded (`user.mfa_reset` kind; 202 + `approval_id`, repeat with `?approval_id=`) when `require_approvals` is on. |
| GET | `/api/v1/auth/oidc/config` | public | `{enabled, issuer, client_id, redirect_uri, scopes}` (no secret). |
| GET | `/api/v1/auth/oidc/start` | public | Creates single-use state (10 min) + nonce + PKCE; returns `{authorization_url, state}`. 409 when OIDC is not configured. |
| POST | `/api/v1/auth/oidc/callback` | public | `{code, state}` → same session payload as password login. 402 when the user's tenant lacks the Enterprise `sso` feature; 401/403 on verification, domain, verified-email or auto-provision failures. |

**Credential channel:** session tokens (`ats_…`) and API keys (`at_…`) are both accepted via
`X-API-Key` or `Authorization: Bearer`; `get_auth` resolves the user's current role per
request, so role changes and disabling take effect immediately.

## Auth & administration

| Method | Path | Roles | Description |
|---|---|---|---|
| POST | `/api/v1/auth/keys` | admin | `{name, role, description?, expires_in_days?}` → raw key shown once. Plan key-count limit enforced (402). |
| POST | `/api/v1/auth/verify` | any key | `{tenant_id, role, key_name}`. |
| GET | `/api/v1/auth/keys` | admin | List keys (never hashes or raw keys). |
| POST | `/api/v1/auth/keys/{id}/rotate` | admin | New key same role/name; old revoked; `rotated_from` link. |
| POST | `/api/v1/auth/keys/{id}/revoke` | admin | Query `reason=`. Cannot revoke the last active admin key (422). |
| GET | `/api/v1/org` | read | Org name, plan, settings, effective values (**incl. `require_approvals`**), limits, features. |
| PUT | `/api/v1/org` | admin | `{name?, retention_days?, allow_content?, require_approvals?}`; retention above plan limit → 402. |
| POST | `/api/v1/admin/plan` | admin | `{plan: community\|professional\|enterprise}` — billing-ready edition switch (audited as `org.plan`); unknown → 422. |
| GET | `/api/v1/entitlements` | read | Plan limits + feature flags. |
| GET | `/api/v1/usage` | read | Query `days≤366`: daily + total usage counters (`events_ingested`, `executions_started`, `outputs_produced`, `detections_created`, `certificates_issued`). |
| POST | `/api/v1/admin/retention/run` | admin | Query `dry_run=true\|false`. Prunes raw events older than tenant retention; advances chain floor anchor; audited. |
| GET | `/api/v1/audit` | admin | Latest audit rows (hash-chained) `limit≤500`. |
| GET | `/api/v1/overview` | read | Aggregated dashboard counts (SQL aggregates), open incidents, recent integrity events, open detections, recent detections. |

## WebAuthn / passkeys, SAML 2.0, SCIM 2.0 (v0.11.0)

| Method | Path | Roles | Description |
|---|---|---|---|
| GET | `/api/v1/auth/webauthn/config` | public | `{enabled, rp_id, rp_name, origin}`. |
| POST | `/api/v1/auth/webauthn/register/options` | session user | Start passkey enrolment; returns creation options + single-use challenge (5 min TTL). |
| POST | `/api/v1/auth/webauthn/register/verify` | session user | `{credential, name}` → stored `UserPasskey` (COSE public key, sign count, transports). Origin/RP ID/attestation verified; 400 on failure; 409 on duplicate. |
| GET | `/api/v1/auth/webauthn/passkeys` | session user | List own passkeys. |
| DELETE | `/api/v1/auth/webauthn/passkeys/{id}` | session user | Remove own passkey. |
| POST | `/api/v1/auth/webauthn/login/options` | public | Optional `?email=` to restrict allowed credentials; returns request options + challenge. |
| POST | `/api/v1/auth/webauthn/login/verify` | public | `{credential}` → `{session_token, user, ...}`; sign-counter regression and wrong origin rejected (401). |
| GET | `/api/v1/auth/saml/config` | public | SAML enabled/provider summary. |
| GET | `/api/v1/auth/saml/metadata` | public | SP metadata XML (`application/samlmetadata+xml`). |
| GET | `/api/v1/auth/saml/start` | public | Optional `?relay_state=`; returns `{authorization_url, request_id}` (HTTP-Redirect deflated AuthnRequest). |
| POST | `/api/v1/auth/saml/acs` | public | Form `SAMLResponse` (+ optional `RelayState`) → `{session_token, user, ...}`; `signxml` signature verification, Issuer/Audience/Destination/validity checks, single-use assertion replay guard, Enterprise gating. |
| GET | `/scim/v2/ServiceProviderConfig` | public | SCIM capability discovery. |
| GET/POST | `/scim/v2/Users` | admin (Enterprise + `AEGISTRACE_SCIM_ENABLED`) | `?filter=userName eq "..."`; POST provisions a user (201). |
| GET/PATCH/DELETE | `/scim/v2/Users/{id}` | admin | PATCH active/displayName/userName/roles (RFC 7644 PatchOp); DELETE deactivates + revokes sessions; last-active-admin guard returns 422 `scimType: mutability`. |
| GET/POST | `/scim/v2/Groups` | admin | Static group membership lists. |
| GET/DELETE | `/scim/v2/Groups/{id}` | admin | Read/delete group. |

Signing-key/pluggable signer env (not an endpoint): `AEGISTRACE_SIGNER_MODE=local|pem|external`
+ `AEGISTRACE_SIGNER_KEY_PEM` (see `OPERATIONS.md`).

## Operations endpoints

| Path | Auth | Description |
|---|---|---|
| `/healthz` | none | Liveness `{status, version}`. |
| `/readyz` | none | DB connectivity + signing-key readiness (503 on failure); returns `key_id` when ready. |
| `/metrics` | admin key | Prometheus text counters (`events_ingested`, `events_queued`, `components_compromised`, `api_keys_rotated`, `detection_feedback`, `executions_erased`, `http_requests_total`, `http_requests_errors_total`, ...) + `http_duration_ms_<2xx|4xx|5xx>_{p50,p95}_ms` gauges + `aegistrace_ingest_queue_depth` + `aegistrace_pending_approvals` gauges. |

## Errors

`400` malformed id, `401` missing/invalid/expired key, `402` plan limit exceeded,
`403` role insufficient, `404` not found (tenant-scoped — cross-tenant ids return 404),
`409` name conflict, `422` validation/business rule, `429` rate limited, `503` queue full.
