# Prioritised User Stories & Surface Mapping — AegisTrace v0.9.2

Every story maps to real API routes (`API_REFERENCE.md` / `backend/app/api/*.py`) and console
pages (`frontend/app/app/*`). Priorities: **P0** = pilot-blocking core, **P1** = enterprise
readiness, **P2** = governance / admin.

## P0 — Core verification loop

### US-01 · Instrument an agent and see its execution
_As a platform engineer, I want to add provenance instrumentation with minimal code change._
- **API:** `POST /api/v1/events/batch` (agent/operator/admin), `GET /api/v1/executions`,
  `GET /api/v1/executions/{ident}`, `GET /api/v1/executions/{ident}/passport`.
- **Console:** `/app/executions`, `/app/executions/[id]`.
- **SDK:** `aegistrace.init(...)`, `@aegistrace.trace`, `aegistrace.step(...)`,
  `aegistrace.pin_prompt`, `record_output`; TS `withRun`/`step`.
- **Acceptance:** after a run, the execution exists with status `completed`; without a
  baseline its trust state is `UNKNOWN` (never `TRUSTED`); `step.ended` events create ordered
  steps and `execution -step→ component` edges; content is hashed by default.

### US-02 · Register the expected contract and detect deviations
_As a security engineer, I define what a compliant execution looks like._
- **API:** `POST /api/v1/baselines`, `GET /api/v1/baselines`, `GET /api/v1/integrity-events`.
- **Console:** baseline documents visible via API; integrity events on `/app/executions/[id]`
  and `/app` overview.
- **Modes:** `sequence`, `allowed_set`, `policy_only`; pins `component_digests`,
  `prompt_hashes`, `allowed`, `allowed_destinations`, `document_hashes`.
- **Acceptance:** compliant run → `TRUSTED` + certificate; pinned digest change →
  `digest_mismatch` (critical) → `UNTRUSTED`; missing pinned evidence → deviation (`HIGH` or
  `prompt_mismatch`); zero steps → `missing_provenance` → `UNKNOWN`.

### US-03 · Triage runtime detections
_As a responder, I see explainable runtime threat findings and record feedback._
- **API:** `GET /api/v1/detections`, `GET /api/v1/detections/summary`,
  `GET /api/v1/detections/{id}`, `POST /api/v1/detections/{id}/feedback`,
  `GET /api/v1/security/summary`.
- **Console:** `/app/security` (Security Centre), detection tiles on `/app`.
- **Rules:** 14 rules `AT-D001..AT-D014` v1.1.0 (see `CURRENT_ARCHITECTURE.md` §5).
- **Acceptance:** each finding carries `rule_id`, `rule_version`, `severity`, `confidence`,
  `basis` (`observed`|`inferred`); feedback transitions `open|acknowledged|false_positive|
  resolved`, writes an audit row and increments `detection_feedback`; detections do not change
  trust unless policy enables `enforce_detections`.

### US-04 · Compromise propagation and blast radius
_As a security lead, when a dependency is compromised I need everything it influenced._
- **API:** `POST /api/v1/components/{id}/trust` (`COMPROMISED`|`TRUSTED`),
  `GET /api/v1/components`, `GET /api/v1/components/{id}/impact`,
  `GET /api/v1/impact/components/{id}?since=&until=`, `GET /api/v1/incidents`,
  `POST /api/v1/incidents/{id}/actions`.
- **Console:** `/app/components`, `/app/incidents`.
- **Acceptance:** `COMPROMISED` marks dependent executions `UNTRUSTED`, quarantines outputs,
  revokes ACTIVE certificates, opens an incident with hop-by-hop evidence; blast radius
  separates confirmed vs possible exposure, gives exposure window, dependent components,
  outputs, certificates, affected users and remediation; `TRUSTED` recovers the component but
  historical outputs stay untrusted until re-executed with `rerun_of` → `RE-CERTIFIED`.

### US-05 · Independent offline evidence verification
_As an auditor, I verify an execution record without trusting the dashboard or database._
- **API:** `GET /api/v1/executions/{ident}/evidence`, `GET /api/v1/certificates`,
  `GET /api/v1/certificates/{serial}`, `POST /api/v1/certificates/{serial}/verify`,
  `GET /api/v1/keys/public` (unauthenticated), `GET /api/v1/keys`.
- **Console:** `/app/evidence`, `/app/certificates`, export button on `/app/executions/[id]`.
- **CLI:** `aegistrace-verify bundle <file> --public-key <pem>`,
  `aegistrace-verify certificate <file> --public-key <pem> [--fingerprint sha256:...]`,
  `aegistrace-verify dsse <envelope> --public-key <pem>`.
- **Acceptance:** exit 0 for valid bundle/certificate/DSSE; exit 1 after modifying core bundle
  content, signature, certificate subject, or event payload; certificates signed by a revoked
  signing key fail verification.

### US-06 · Causal provenance exploration
_As an analyst, I trace what influenced an execution and what depends on a component._
- **API:** `GET /api/v1/graph/traverse?node_kind=component|execution|output&node_id=<uuid>&direction=forward|backward&max_depth<=10`,
  `GET /api/v1/executions/{ident}/graph`, `GET /api/v1/executions/{ident}/lineage`.
- **Console:** `/app/graph` (Causal Provenance Explorer), graph on `/app/executions/[id]`.
- **Acceptance:** per-hop `confidence` (STEP/PRODUCED 1.0, DEPENDS_ON 0.8/hop) and `basis`
  (`observed_causal_edge` vs `declared_dependency`); edges carry expected/deviation markers.

### US-07 · Investigate and produce a report
_As an incident responder, I manage a case with a merged timeline and deterministic report._
- **API:** `POST/GET /api/v1/investigations`, `GET/PATCH /api/v1/investigations/{ident}`,
  `POST .../notes`, `GET .../timeline`, `POST .../report`,
  `POST .../ai-summary` (opt-in, 409 unless configured).
- **Console:** `/app/investigations`, `/app/investigations/[id]`.
- **Acceptance:** timeline merges notes, exposure, detections, outputs, certificates and
  incidents; report is deterministic from stored evidence; AI summary is labelled
  `ai_generated: true` with disclaimer and never replaces the report.

## P1 — Enterprise controls

### US-08 · Two-person approvals
- **API:** `POST/GET /api/v1/approvals`, `GET /api/v1/approvals/{id}`,
  `POST /api/v1/approvals/{id}/decide`; guarded endpoints return 202 when
  `require_approvals=true` (`PUT /api/v1/org`).
- **Console:** Pending approvals queue on `/app/admin`.
- **Kinds:** `execution.erase`, `key.revoke`, `key.rotate`, `signing_key.revoke`,
  `signing_key.rotate`, `policy.update`, `retention.run`, `user.mfa_reset`.
- **Acceptance:** requester cannot decide own request (422); decision is final; payload hash
  must match the guarded call; approved id is single-use (`CONSUMED`); all transitions audited.

### US-09 · Console users, sessions, MFA, lockout, SSO
- **API:** `/api/v1/users*`, `/api/v1/auth/login|logout|me|sessions|me/password`,
  `/api/v1/auth/me/mfa/enroll|activate|disable`, `/api/v1/users/{id}/mfa-reset`,
  `/api/v1/auth/oidc/config|start|callback`.
- **Console:** login page `/login`, Administration → My security / Team / Active sessions.
- **Acceptance:** scrypt passwords; 12h default session TTL; TOTP replay of same 30s step
  rejected; 8 failures lock 15 min (423 only after correct password); admin reset-MFA clears
  MFA + lockout + sessions; OIDC callback enforces Enterprise `sso` (402 otherwise).

### US-10 · Retention and erasure with verifiable chains
- **API:** `POST /api/v1/admin/retention/run?dry_run=`, `DELETE /api/v1/executions/{ident}?reason=`,
  `GET /api/v1/evidence/chain/verify`, `GET /api/v1/evidence/chain/verify-full`,
  `GET /api/v1/evidence/chain/checkpoint`, `GET /api/v1/audit`, `GET /api/v1/audit/verify`.
- **Console:** `/app/admin` (retention dry run / enforce), `/app/evidence`.
- **CLI:** `scripts/anchor_checkpoints.py capture|verify`, `scripts/compliance_report.py`.
- **Acceptance:** retention prunes expired raw events and advances floor; erasure writes
  `erasure_log` and audit row; chain verify remains `valid: true`; unauthorised gap or modified
  row yields `valid: false` with error detail.

### US-11 · Policy tuning, simulation and revisions
- **API:** `GET /api/v1/policies`, `PUT /api/v1/policies/{id}`,
  `GET /api/v1/policies/{id}/revisions`, `POST /api/v1/policies/{id}/test`.
- **Console:** `/app/policies` (Policy Centre), `/app/settings`.
- **Acceptance:** rules validated (severity mappings, booleans, confidence 0..1); each update
  creates a numbered `PolicyRevision`; simulator returns `resulting_state`, `worst_severity`,
  `enforced_detections`, `quarantine_outputs`, `would_certify` without persisting.

## P2 — Scale, reporting, deployment

### US-12 · Reports, inventory and ML-BOM
- **API:** `GET /api/v1/reports/compliance?days=&format=json|markdown` (402 on Community),
  `GET /api/v1/inventory`, `GET /api/v1/inventory/cyclonedx`, `GET /api/v1/projects`,
  `GET /api/v1/usage`, `GET /api/v1/usage/export?days=`.
- **Console:** `/app/reports`.
- **Acceptance:** report includes disclaimer, chain verification status, limitations;
  CycloneDX export is `specVersion 1.5` with typed components and SHA-256 hashes.

### US-13 · Async ingestion at scale
- **API:** `POST /api/v1/events/batch` (202 + `job_id` when async), `GET /api/v1/ingest/jobs/{job_id}`.
- **Ops:** `python -m backend.app.collect.worker`; Docker Compose `worker` service.
- **Acceptance:** 503 + `Retry-After` at `AEGISTRACE_INGEST_QUEUE_MAX`; atomic job claim; 2,400
  events across 8 clients on PostgreSQL 16 → 0 errors and both chains valid.

### US-14 · Operability and observability
- **API:** `GET /healthz`, `GET /readyz` (DB + signing key), `GET /metrics` (admin key).
- **Console:** `/app` overview; `/app/admin` usage and audit.
- **Acceptance:** all metrics listed in `docs/operations/DASHBOARDS_ALERTS.md` emitted; `/readyz`
  returns 503 with reason when DB or signing key unavailable.

### US-15 · Administration and key lifecycle
- **API:** `POST/GET /api/v1/auth/keys`, `POST .../{id}/rotate|revoke`,
  `POST /api/v1/keys/rotate`, `POST /api/v1/keys/{key_id}/revoke`, `GET/PUT /api/v1/org`,
  `POST /api/v1/admin/plan`, `GET /api/v1/entitlements`.
- **Console:** `/app/admin` (Organisation & plan, API keys, Usage, Audit trail).
- **Acceptance:** last active admin key cannot be revoked (422); rotation links `rotated_from`
  and revokes old; signing-key rotation updates live signer immediately; plan limits enforced
  (402 on exceed).

### US-16 · Reference/benchmark surfaces
- **Console:** `/app/attackbench`, `/app/integrations`.
- **Acceptance:** AttackBench page renders bundled results inside container; Integrations page
  shows honest per-provider verification status.

## Story → surface matrix

| Story | Pri | Key API routes | Console pages |
|---|---|---|---|
| US-01 | P0 | `/events/batch`, `/executions*` | `/app/executions`, `/app/executions/[id]` |
| US-02 | P0 | `/baselines`, `/integrity-events` | `/app/executions/[id]` |
| US-03 | P0 | `/detections*`, `/security/summary` | `/app/security`, `/app` |
| US-04 | P0 | `/components*`, `/impact/components/{id}`, `/incidents*` | `/app/components`, `/app/incidents` |
| US-05 | P0 | `/executions/{id}/evidence`, `/certificates*`, `/keys/public` | `/app/evidence`, `/app/certificates` |
| US-06 | P0 | `/graph/traverse`, `/executions/{id}/graph|lineage` | `/app/graph`, `/app/executions/[id]` |
| US-07 | P0 | `/investigations*` | `/app/investigations`, `/app/investigations/[id]` |
| US-08 | P1 | `/approvals*` | `/app/admin` |
| US-09 | P1 | `/users*`, `/auth/*` | `/login`, `/app/admin` |
| US-10 | P1 | `/admin/retention/run`, `DELETE /executions/{id}`, `/evidence/chain/*`, `/audit*` | `/app/admin`, `/app/evidence` |
| US-11 | P1 | `/policies*` | `/app/policies`, `/app/settings` |
| US-12 | P2 | `/reports/compliance`, `/inventory*`, `/projects`, `/usage*` | `/app/reports` |
| US-13 | P2 | `/events/batch` (async), `/ingest/jobs/{id}` | — |
| US-14 | P2 | `/healthz`, `/readyz`, `/metrics` | `/app` |
| US-15 | P2 | `/auth/keys*`, `/keys*`, `/org`, `/admin/plan`, `/entitlements` | `/app/admin` |
| US-16 | P2 | — (bundled static + `/executions`) | `/app/attackbench`, `/app/integrations` |

## Out of scope for v0.9.2 (roadmap stories)

Per-project RBAC, WebAuthn/passkeys, SAML/SCIM, live IdP/provider smoke tests, KMS/HSM or
Sigstore signing, WORM shipping of checkpoints, OpenTelemetry export, multi-region
deployment, billing/payment integration. See planned `ROADMAP.md` (being created separately)
and `SECURITY_ROADMAP.md`.
