# Changelog

All notable changes to AegisTrace. Format based on Keep a Changelog; versioning follows semver.

## [0.11.0] — 2027-01-02

Closes the remaining locally implementable backlog cards (002, 003, 005). Adds two
runtime dependencies to the backend (`webauthn>=3.1`, `signxml>=5.6`) and one Alembic
migration (`a1f2c3d4e5f6`).

### Post-0.11.0 audit cycle (2027-01-02, unreleased commits on `main`)

- **SDK failure telemetry** (`_failures.py`; all provider/tool wrappers): failed model/tool
  calls now record an observed step (`error_type`, `error_hash`, `failed: true`; message
  never stored) and re-raise unchanged.
- **Retention**: expired `WebAuthnChallenge` + `SamlState` rows pruned (`expired_webauthn_challenges`,
  `expired_saml_states`); live rows kept.
- **SCIM last-active-admin guard** (422 `scimType: mutability`).
- **Cross-language golden vectors** (`tests/golden/canonical_vectors.json`; Python + TS tests).
- **OTLP/HTTP JSON GenAI span ingestion** — opt-in `POST /api/v1/ingest/otlp/v1/traces`
  (`AEGISTRACE_OTEL_INGEST_ENABLED=true`); maps `gen_ai.*`/`mcp.*`/`gen_ai.tool.name`/
  `retrieval.index` spans to provenance events; content-like attributes hashed only; bounded
  (500 spans/request); 4 tests.
- **Console passkeys UI** — login "Passkey" tab, AdminClient "My security · passkeys"
  (enrol/list/remove), "Identity providers (status)" panel (WebAuthn/OIDC/SAML/SCIM),
  `frontend/app/api/webauthn/route.ts`, `frontend/lib/webauthn.ts`.
- **Offline verifier hardening** from fuzzing (`sdk/aegistrace/verify.py`): non-dict
  attestation/events/execution/signer/tenant shapes rejected safely, never raise;
  `backend/tests/test_verify_fuzz.py` (27 tests incl. 200 random mutations).
- **Docs**: README/ROADMAP/SECURITY/ENTERPRISE_GUIDE/API_REFERENCE/DATA_RETENTION/INTEGRATIONS
  synced to v0.11.0; `docs/audit/*` deliverables; AttackBench/DetectionBench refreshed.


### Added
- **WebAuthn / passkeys (card 002)** — `backend/app/api/webauthn.py` + `UserPasskey` /
  `WebAuthnChallenge` models. Endpoints: `GET /api/v1/auth/webauthn/config`,
  `POST /api/v1/auth/webauthn/register/options|verify`, `GET/DELETE /api/v1/auth/webauthn/passkeys[/{id}]`,
  `POST /api/v1/auth/webauthn/login/options|verify`. Server-side single-use challenges
  (5 min TTL), RP ID / origin verification via the `webauthn` library (COSE/CBOR parsing),
  sign-counter clone/replay guard, session issuance (`ats_...`), audit rows
  (`user.passkey_register`, `auth.login` method=webauthn). Config:
  `AEGISTRACE_WEBAUTHN_RP_ID`, `AEGISTRACE_WEBAUTHN_RP_NAME`, `AEGISTRACE_WEBAUTHN_ORIGIN`.
  No console enrolment UI yet (API-only in this release; documented).
- **SAML 2.0 SSO (card 003)** — `backend/app/core/saml.py` + `backend/app/api/saml.py` +
  `SamlState` model + `AuthProvider.SAML`. HTTP-POST Web SSO profile: SP metadata
  (`GET /api/v1/auth/saml/metadata`), redirect AuthnRequest (`GET /api/v1/auth/saml/start`),
  ACS (`POST /api/v1/auth/saml/acs`) with enveloped XML signature verification via
  `signxml` against the configured IdP X.509 cert, Issuer/Destination/Audience/Recipient
  and NotBefore/NotOnOrAfter checks with clock skew, assertion-ID replay protection,
  Enterprise `sso` entitlement gating, optional JIT provisioning, allowed-domain filter,
  and `auth.login` audit rows (method=saml). Disabled unless `AEGISTRACE_SAML_ENABLED=true`
  plus IdP entity/SSO URL/cert are configured.
- **SCIM 2.0 provisioning (card 003)** — `backend/app/api/scim.py` + `ScimGroup` model.
  `/scim/v2/ServiceProviderConfig`, `/Users` (list with simple `userName eq` filter,
  create 201, get, PATCH active/displayName/userName/roles, DELETE = deactivate + revoke
  sessions), `/Groups` (create/list/get/delete, static membership). Admin principal
  scoped to its own tenant, requires `AEGISTRACE_SCIM_ENABLED=true` + Enterprise plan.
- **Pluggable signer boundary (card 005)** — `backend/app/evidence/signer.py` defines the
  `Signer` protocol (`sign`, `public_key`, `public_key_pem`), `LocalEd25519Signer`,
  `PemEd25519Signer` (PEM injected via `AEGISTRACE_SIGNER_KEY_PEM`; private key never
  persisted to disk), `ExternalKeySigner` / `make_external_signer` adapter boundary for
  KMS / HSM / Sigstore signers, and `build_signer(settings)` mode selection
  (`AEGISTRACE_SIGNER_MODE=local|pem|external`). Key registry seeds the public PEM for
  injected keys and verifies the injected key matches the registered public key.

### Tests
- `backend/tests/test_signer.py` (4 tests), `backend/tests/test_webauthn.py` (1 full ceremony
  test with a software ES256 authenticator incl. wrong origin, replay, counter, unknown
  credential), `backend/tests/test_saml_scim.py` (4 tests: disabled/metadata, signed SAML
  full flow + rejection matrix, SCIM gates, SCIM user lifecycle + groups + cross-tenant
  isolation). Full backend suite: **212 passed** (SQLite). Migration gate: zero schema drift.

## [0.10.1] — 2027-01-02

Audit-fix release from the Startup Lifecycle Audit phase: two independent fresh-context
reviewers (security + correctness) reviewed the v0.9.3..bb460da release diff, every finding was
verified against the code and fixed. Full record: `docs/security/V0.10-AUDIT.md`.

### Fixed
- **Console: `/app/executions/[id]` failed to render** whenever a step digest or execution
  fingerprint was shown — `CopyableHash` attached an `onClick` handler from the server-safe
  `ui.tsx` module, which React rejects from a Server Component (*Event handlers cannot be
  passed to Client Component props*). Moved to `frontend/components/CopyableHash.tsx`
  (`"use client"`); added an E2E regression check that opens a seeded execution's detail page
  and asserts a copy control is present (`frontend/tests/e2e.mjs`).
- **Benchmark harness** (`benchmarks/pg_colocated_bench.py`): `--workers/--batches-per-worker/
  --batch-size` were ignored when invoking the load probe (artefact misreported the workload
  and the ok-gate failed for non-default values); `--db-image` was recorded but not used;
  `--keep` was parsed but ignored; the bootstrap key was a hard-coded literal that ignored
  `--api-key`; API image metadata and the "built image" caveat were string-derived instead of
  observed. All flags are now threaded; the DB password is random per run and the bootstrap
  key is the `--api-key` value (random `at_bench_…` when omitted); command echo redacts
  secrets; a pre-existing network fails fast instead of being reused/deleted; the results JSON
  records the running image id and the `/healthz` version observed.
- **PostgreSQL PITR drill**: `diagnostics()` could raise inside the failure handler (hung or
  missing docker), skipping cleanup and masking the original error. Diagnostics are now
  non-raising and cleanup is always attempted.
- **OpenTelemetry exporter**: endpoint credentials (userinfo/query) are stripped from all log
  lines (`sanitize_endpoint`); a startup warning is logged when `otel_headers` would travel
  over plaintext `http://`; `url.path` is truncated to 1024 characters before buffering so
  unauthenticated long paths cannot amplify memory or evict real spans; `OPERATIONS.md` §8
  updated (https example, secret-handling notes, path cap, plaintext warning).
- **Evidence capture script** (`frontend/scripts/capture-evidence.mjs`): output directory now
  resolves relative to the script file, so repo-root invocation lands in
  `<repo>/.ecc/frontend-evidence`; report statuses derive from measured findings instead of
  hard-coded "pass"; adds `overallStatus` and exits 1 when findings exist.
- **Tests**: `test_collector_errors_are_swallowed` now waits for a request that actually
  received HTTP 500 (stub records `status_sent`); +3 OTel hardening tests (`sanitize_endpoint`,
  path truncation, no userinfo in failure logs); +4 tooling tests
  (`backend/tests/test_tooling_audit.py`: redaction, flag threading, no secrets persisted).
  Backend suite: **206 passed** (SQLite); frontend lint 0 errors + production build; live
  Playwright E2E confirms the execution-detail page renders.
- **Docs**: `docs/security/V0.10-AUDIT.md`, ADR-007/008/009 in `docs/decisions/ADR-index.md`,
  v0.10 stage ledger in `.ecc/project-state.md`, SBOM/version 0.10.1.

### Audit evidence
- Local scans on the v0.10 scope: **semgrep** `p/python` + `p/typescript` → 0 findings;
  **gitleaks** (`v0.9.3..HEAD`, 15 commits) → no leaks; **bandit** `-ll` on changed code → clean
  after reviewed-benign `# nosec B108` annotations for container-internal `/tmp` paths in the
  PITR drill.
- Independent reviewers raised **17 findings** (6 security, 11 correctness; CopyableHash by
  both): 16 unique, all confirmed, all fixed, 0 rejected. Deferred: capture-evidence's loading /
  partial / permission content-state statuses remain prose assertions (not measured).

## [0.10.0] — 2027-01-01

Team-orchestration pass (`v0.10-pass-1`, branch `team/v0.10-orchestration`, three parallel
subagents with disjoint file ownership; single integrator merge). Board: `.ecc/agent-kanban.json`,
`docs/reports/V0.10-REPORT.md`, self-review `docs/agent-state/V0.10-REVIEW.md`.

### Added — OpenTelemetry OTLP/HTTP JSON export (card 004)
- **Opt-in OTLP/HTTP JSON exporter** (`backend/app/observability/otel.py`, zero new
  dependencies, built on `httpx`): complete no-op when `AEGISTRACE_OTEL_ENDPOINT` is unset
  (no task, no network, `app.state.otel_exporter` stays `None`).
- Metrics → `POST {endpoint}/v1/metrics`: `aegistrace_http_requests_total`,
  `aegistrace_http_requests_errors_total` (monotonic sums, always present), any other
  in-process counter, and `aegistrace_http_duration_ms_<2xx|4xx|5xx>_p50_ms` / `_p95_ms`
  gauges from a new thread-safe `Metrics.snapshot()` accessor (`core/metrics.py`).
- Traces → `POST {endpoint}/v1/traces`: one server span per HTTP request (`HTTP <METHOD>`,
  kind 2, `traceId`/`spanId` = the request's W3C trace context, `http.request.method`,
  `http.route`/`url.path`, `http.response.status_code`, status OK/ERROR; `/healthz`,
  `/readyz`, `/metrics` skipped; inbound `traceparent` becomes `parentSpanId`).
- Bounded span buffer (`AEGISTRACE_OTEL_MAX_BUFFER`, oldest dropped), background asyncio
  flush task started in lifespan + final flush on shutdown, interval clamped 0.05–3600 s
  (`AEGISTRACE_OTEL_EXPORT_INTERVAL_SECONDS`), extra headers via
  `AEGISTRACE_OTEL_HEADERS` (JSON), `AEGISTRACE_OTEL_SERVICE_NAME`, 3 s timeout, collector
  errors swallowed at debug (never affect request handling).
- Config fields (`otel_endpoint`, `otel_service_name`, `otel_export_interval_seconds`,
  `otel_headers`, `otel_max_buffer`) pre-added by the integrator in `core/config.py`.
- 12 tests (`backend/tests/test_otel.py`: builders/snapshot/clamp/buffer/no-op/lifespan/
  stub-collector e2e/500 tolerance); `OPERATIONS.md` §8 documents env vars, exported names
  and limitations (OTLP/HTTP JSON only — not gRPC, not the OTel SDK; best-effort delivery).

### Added — PostgreSQL PITR / WAL-archive restore drill (card 006)
- **`scripts/pg_pitr_drill.py`** (repeatable, `--help`): throwaway `aegis-pitr-<hex>`
  PostgreSQL 16 container with `wal_level=replica`, `archive_mode=on`,
  `archive_command='test ! -f /archive/%f && cp %p /archive/%f'`; `alembic upgrade head`;
  phase-1 hash-chained seed via `append_raw_event`/`append_audit` (2 executions, 8 raw
  events, 3 audit rows); `pg_switch_wal`; `pg_basebackup`; target time `T`; phase-2 seed
  after `T` (12 raw events total); stop primary; restore into a second data dir with
  `recovery.signal` + `restore_command` + `recovery_target_time=T` +
  `recovery_target_action=promote` on port 55441; verify with `verify_all_chains` +
  counts (phase-1 state restored, phase-2 rows absent); manifest
  `aegistrace-pg-pitr-drill-v1`; cleanup unless `--keep-container`.
- **Recorded runs** (manifest `ok: true`, 12/12 assertions): agent run
  `docs/reports/pg-pitr-drill/aegistrace-pg-pitr-20270101T142746Z.json` (45.9 s: 8 raw/3
  audit restored vs 12/5 before restore, `chains_valid: true`, 3 WAL segments archived,
  promoted on timeline 2) and an **independent integrator re-run**
  `…20270101T144652Z.json` (same assertions, ok=true).
- Evidence-backed deviation: the base backup is taken **before** `T`/phase-2 — a scratch
  variant with the backup after phase-2 failed on PG 16.16 with `FATAL: recovery ended
  before configured recovery target was reached`; documented in the script docstring,
  manifest and `DISASTER_RECOVERY.md`.
- `DISASTER_RECOVERY.md`: production WAL-archiving requirements (`archive_timeout`,
  `pg_stat_archiver` monitoring, durable off-host archive), 10-step restore-to-time
  procedure, drill usage/exit codes, recorded result table, caveats (single-node local
  Docker drill; managed-PG PITR/streaming standbys/cross-region failover not covered).

### Added — co-located PostgreSQL benchmark + pool-sizing validation (card 009)
- **`benchmarks/pg_colocated_bench.py`**: builds/reuses an API image
  (`aegis-bench-api:v0.9.3` from `deploy/Dockerfile.backend`), runs PostgreSQL 16 + API +
  load client on one Docker network, fresh DB per run (drop/create + Alembic), drives
  `benchmarks/load_test.py` (8 workers × 15 batches × 20 events = 2,400 events), collects
  results, cleans up its own `aegis-bench-*` containers/network.
- **Results** (`docs/benchmarks/pg-colocated-2027-01-01.json`): default pool 10/20 →
  83.0 ev/s, p50/p95/p99 1.62/2.45/7.22 s; tuned pool 16/32 → 86.3 ev/s, p50/p95/p99
  1.67/2.45/5.41 s; **0 errors, raw + audit chains valid (2,400 rows) on both**.
- Honest reading (`BENCHMARK_METHODOLOGY.md` §5c): co-location did **not** materially
  change throughput vs the v0.8 round-trip-bound run (88 ev/s); pool tuning is within noise
  because chain appends serialise per tenant and uvicorn runs a single worker; same Docker
  Desktop VM, not bare metal — a concurrency-correctness / regression signal, not a capacity
  benchmark.

### Verification at 0.10.0
- SQLite: **199 backend tests pass** (187 v0.9.3 + 12 OTel); PostgreSQL 16: **198 passed,
  1 skipped** (SQLite-only backup test). The PG gate surfaced a test-side race in
  `test_otel.py` (waited only for export paths, then asserted the newest metrics body →
  startup 0.0 body could still be latest under load); fixed by waiting for the metrics body
  to report the requests (`a41ba9a`) — no product code change.
- ruff / bandit `-ll` / secret scan / migration gate zero drift; AttackBench + DetectionBench;
  TS SDK 19 unit (1 live skip); frontend lint + build; PITR drill independent re-run ok;
  signed 0.10.0 release manifest verified offline.

## [0.9.3] — 2027-01-01

### Added — TOTP secret at-rest encryption
- **AES-256-GCM encryption of `users.totp_secret`** (`enc:v1:<base64(nonce||ct)>`, random 96-bit
  nonce, fixed AAD `aegistrace:totp-secret:v1`). Key precedence: `AEGISTRACE_TOTP_ENCRYPTION_KEY`
  (base64 32 bytes) → generated dev fallback `backend/keys/totp.key` (0600 best-effort next to
  the signing key). Legacy plaintext secrets still verify and are transparently re-encrypted on
  activation. Tampered/wrong-key ciphertext fails closed (login 401, never 500).
  Helpers in `backend/app/core/security.py` + `core/totp.py`, wired via
  `identity.set_totp_secret/get_totp_secret`, `api/users.py` enroll/activate/login.
  Tests in `test_mfa.py` (+5). Regression tests in new `test_security_review.py` (7 tests:
  cross-tenant session/MFA/approval IDOR, non-admin key rotate/revoke, encrypted TOTP
  fail-closed, chain-head tamper via API, rate-limit isolation).

### Added — SDK integration tests & robustness
- **13 new SDK integration tests** (`backend/tests/test_sdk_integrations.py`, fake providers,
  no network): Anthropic sync/async, Gemini `google.genai` client sync + `aio` async, LiteLLM
  sync/async + streaming, LangChain callback handler (LLM/tool/retriever/error), LlamaIndex
  handler, MCP session sync/async + attestation, `@tool` sync/async/error, RAG
  `record_retrieval`, OpenAI uninstrument restoration. Coverage rises to **89%** overall;
  Anthropic 0%→covered, all integrations 60–92%.
- SDK integrations: `uninstrument` now restores original wrapped methods (openai, anthropic,
  azure_openai, bedrock, gemini, huggingface, litellm); Gemini wraps `client.aio.models`
  async surface; `@tool` decorator supports async and records error steps without leaking
  messages; Python 3.11+ cleanups (`datetime.UTC`, `typing.Self`, `collections.abc.Callable`).

### Added — Project Factory documentation
- `ROADMAP.md`, `docs/product/PRD.md`, `docs/product/USER_STORIES.md`,
  `docs/architecture/CURRENT_ARCHITECTURE.md`, `docs/security/V0.9-SECURITY-REVIEW.md`,
  `docs/compliance/GDPR_DPDP_SOC2_ISO.md` (readiness-not-certification), `docs/business/SECURITY_BRIEF.md`,
  `docs/business/CUSTOMER_ONBOARDING_PACK.md`, `docs/operations/DASHBOARDS_ALERTS.md`.
- Updated `SECURITY.md`, `docs/agent-state/PROJECT-STATE.md` (OPEN Q-14 resolved).

## [0.9.2] — 2027-01-01

### Fixed — CI and PostgreSQL regressions caught by remote GitHub Actions
- **PostgreSQL tenant-edit discard**: `_locked_tenant` on PostgreSQL refreshed the tenant row
  with `populate_existing=True` without flushing pending changes first, discarding unflushed
  org settings / plan / approval toggles during ingestion. Added `session.flush()` before the
  refresh. Verified locally on PostgreSQL 16: **161 passed, 1 skipped** (and CI `postgres`
  job green).
- **CI `sdk-ts` job**: `node --test test/` fails on Node 22 (`Cannot find module .../test`);
  switched to `node --test` (auto-discovery). Verified locally: 20 tests (19 pass, 1 skipped).
- **CI `container-scan` job**: pinned `aquasecurity/trivy-action@v0.36.0` (0.28.0 does not
  exist), pass `trivyignores: .trivyignore`, enforce `exit-code: "1"` on HIGH/CRITICAL.
- **Remaining Dependabot alerts**: upgraded `eslint-config-next` to 16.5.3, overrode
  `typescript-eslint` 8.79.0 (minimatch 11.0.33) and `js-yaml` 4.3.3; fixed the new
  next/link lint rule in `SiteHeader.tsx` (`<a>` → `<Link>`).

### CI
- Remote GitHub Actions run `53120896605` on `main`: **all 7 jobs green** (dependency-audit,
  container-scan, postgres, backend, sdk-ts, frontend, e2e).

## [0.9.1] — 2027-01-01

### Fixed — production bugs found by full Docker Compose + PostgreSQL validation
- **PostgreSQL chain-append deadlock (HIGH)**: concurrent async API enqueues + worker
  ingestion deadlocked on `tenants` row locks (FK `FOR KEY SHARE` locks from child tables
  conflicted with `SELECT ... FOR UPDATE` / no-op `UPDATE` on `tenants`). `_locked_tenant`
  now uses a transaction-scoped PostgreSQL advisory lock (`pg_advisory_xact_lock(hashtextextended(tenant_id, 0))`)
  and a plain refreshed `SELECT` on PostgreSQL; SQLite keeps the WAL write-lock path.
  Verified: 2,400 events, 8 concurrent clients, async PG queue — 0 errors, 120/120 jobs
  done, raw+audit chains valid (see `docs/reports/V0.9-REPORT.md` addendum). Regression test
  added in `test_concurrency.py`.
- **Backend image missing PostgreSQL driver**: `deploy/Dockerfile.backend` installed
  `./backend` without the `[postgres]` extra, crashing at startup in Docker Compose
  (`ModuleNotFoundError: psycopg`). Now installs `./backend[postgres]` and upgrades
  pip/setuptools/urllib3.
- **Backend image leaked local signing key**: `docker build` had no `.dockerignore`, so
  `backend/keys/at_ed25519.pem` (local dev key, untracked) was copied into the image
  (Trivy HIGH secret finding). Added root `.dockerignore` excluding keys, data, VCS,
  venvs and caches.
- **Frontend container build & health**: `deploy/Dockerfile.frontend` now drops npm
  (removes bundled `node-tar` CVEs from runtime), upgrades Alpine base packages (busybox
  CVEs), and compose sets `HOSTNAME=0.0.0.0` (Next.js standalone binds `$HOSTNAME`, which
  Docker sets to the container id, making in-container healthchecks fail). Worker inherits
  the backend HTTP healthcheck, so compose now overrides it with a PID-liveness check.
- **AttackBench page in container**: reads `frontend/benchmarks/attackbench-results.json`
  (bundled copy) with fallback to `docs/benchmarks/...`; previously 404'd in Docker builds.
- **Hydration mismatch (React #418)**: `fmtDate` used local-time getters while servers run
  UTC; now formats deterministic UTC timestamps.
- **Async E2E race**: browser E2E now polls for worker-processed detections when
  `AEGISTRACE_INGEST_ASYNC=true`.

### Changed
- Frontend dependencies upgraded to close Trivy HIGH findings: Next 16.4.5, sharp 0.35.6,
  brace-expansion 5.1.6, cross-spawn 7.1.2, semver 7.8.6, source-map-js 1.3.0.
- `benchmarks/load_test.py` supports async ingestion (accepts 200/202, polls job completion
  before chain verification).
- Added `.trivyignore` with a documented justification for CVE-2025-47273 (Trivy reports
  pip's vendored SBOM `setuptools@70.3.0`; the installed setuptools is 84.2.1).
- Added `.gitleaks.toml` allowlisting the public RFC 6238 test vector in `test_mfa.py`.
- Semgrep clean: parameterized PostgreSQL `statement_timeout` via libpq connect options,
  SQL `COUNT()` instead of `len(all())`, bootstrap key written once to stderr rather than
  the structured logger.

### Verified
- Docker Compose full stack (`postgres:16-alpine`, `backend`, `worker`, `frontend`):
  all 4 healthy; `/readyz` ready v0.9.1; Playwright E2E **34/34 passed** against the live
  stack (including `/app/graph`, AttackBench, async detection triage, investigations,
  password login, TOTP MFA, session revoke).
- 2,400-event async PG load probe: 0 errors, chains valid, 325 ev/s, p50 385 ms, p95 869 ms.
- Backend coverage: 87% (6,172 statements, 803 missed); 162 backend tests.
- Trivy (HIGH/CRITICAL): backend image clean; frontend image clean after fixes.
- Gitleaks: no leaks. pip-audit: no known vulnerabilities. Semgrep: 0 findings.

## [0.9.0] — 2027-01-01

### Security & concurrency
- **Bounded rate-limiter eviction**: `RateLimiter` no longer executes `clear()` when the
  bucket map reaches `MAX_BUCKETS` (10,000) — that reset every client's token bucket at once
  (a trivial DoS bypass). It now evicts the oldest ~10% of buckets and updates LRU order on
  access. Regression test in `backend/tests/test_v09.py`.
- **Security headers extended**: `Content-Security-Policy: default-src 'none'`,
  `Permissions-Policy`, and `Strict-Transport-Security` (HTTPS requests only) added to every
  API response.
- **Signing-key rotation live sync**: `POST /api/v1/keys/rotate` now refreshes
  `app.state.signing_key`, `public_key_pem` and `key_id` immediately (previously the
  in-memory `app.state` stayed on the boot key until restart). Startup resolves the active
  registry key so a rotated key is honoured after restarts.
- **PostgreSQL connection pool + statement timeout**: `AEGISTRACE_DB_POOL_SIZE` (10),
  `AEGISTRACE_DB_MAX_OVERFLOW` (20), `AEGISTRACE_DB_POOL_TIMEOUT` (30s),
  `AEGISTRACE_DB_POOL_RECYCLE` (1800s) and `AEGISTRACE_DB_STATEMENT_TIMEOUT_MS` (30000ms)
  now drive the PostgreSQL engine.

### Observability & operations
- **Expanded `/readyz`**: verifies database connectivity *and* that signing-key material is
  loaded; returns `key_id` and `database: ok` when ready.
- **Expanded `/metrics`** (admin-gated): HTTP request counter, bounded per-status-class
  duration p50/p95 (2xx/4xx/5xx), `aegistrace_ingest_queue_depth`, and
  `aegistrace_pending_approvals`.

### Runtime detections (v1.1.0 — 14 rules)
- **AT-D013** (`rerun_integrity`, observed): flags an execution that declares itself as its
  own `rerun_of` (used to bypass replay detection or claim re-certification).
- **AT-D014** (`mcp_transport`, inferred): flags MCP servers invoked over remote/external
  transports (`http`, `sse`, `streamable_http`, `websocket`, or `remote: true`) outside a
  registered allow-list.
- DetectionBench extended with `self-rerun-claim` and `remote-mcp-transport` (14/14 attacks,
  4/4 benign controls).

### Evidence & verification
- `GET /api/v1/evidence/chain/verify-full`: chain verification plus current signing-key
  registry status in one response.
- Execution detail page now offers **export evidence bundle** (downloads the signed bundle
  for offline `aegistrace-verify bundle`).

### SDK
- **Python SDK collector**: `_post` now deduplicates by `event_id` when merging spooled +
  buffered events, writes the spool atomically via temp-file replace, and on persistent
  failure persists to *either* spool *or* memory (never both) so a later flush cannot
  double-send; `flush()` sends spooled events when the buffer is empty; `pending()`
  includes the spool.

### Frontend & deployment
- **Causal Provenance Explorer** (`/app/graph`): select any component or execution, traverse
  forward (what depends on this) or backward (what influenced this) with explicit depth,
  per-hop confidence and basis, and edge expected/deviation markers. Added to sidebar/mobile
  navigation.
- **Docker frontend build fixed**: `deploy/Dockerfile.frontend` now sets `STANDALONE=1` in the
  build stage (`next.config.ts` only emits `.next/standalone` when `STANDALONE=1`).
- **Docker Compose extended**: worker service (`python -m backend.app.collect.worker`) with
  async ingestion and DB rate limiting, healthchecks for backend/worker/frontend.
- ESLint warnings cleaned up (0 warnings on lint).

### Test results at 0.9.0
- Backend: **161 tests** (151 + 10 new in `test_v09.py`).
- TypeScript SDK: 20/20 (19 unit + live skipped).
- AttackBench 14/14 + 3 benign; DetectionBench 14/14 + 4 benign; baseline comparison and perf
  harness run.
- Frontend: lint clean, production build succeeds including `/app/graph`.

## [0.8.0] — 2026-12-31

### Verified — PostgreSQL 16 (closes the biggest untested claim from v0.6)
- **Full backend suite runs on PostgreSQL**: set `AEGISTRACE_TEST_DATABASE_URL` and each
  test gets a freshly dropped/recreated schema. Result on PG 16: **150 passed, 1 skipped**
  (the SQLite-only backup drill test skips on PG), 0 failed — including the concurrent
  ingest regression test (tenant row-lock serialisation works on PG).
- **Migrations on PostgreSQL**: `alembic upgrade head` runs cleanly from base to head
  (`854c7eeb501f`) against PG 16.
- **Concurrent load probe on PostgreSQL**: 8 workers × 15 batches × 20 events =
  2,400 events, **0 errors, raw + audit chains valid** (`docs/benchmarks/load-results-postgres.json`).
  88 ev/s aggregate, p50 ~1.0 s, p95 ~4.5 s — round-trip bound: statements go through
  Docker Desktop port-forwarding from a Windows host and chain appends serialise on the
  tenant row. Correctness verified; not a tuned PG benchmark.
- **PostgreSQL restore drill** (`scripts/pg_restore_drill.py`): `pg_dump --format=custom`
  → restore into a sibling database → row-count comparison across core tables + hash-chain
  verification → manifest (`aegistrace-pg-restore-drill-v1`). Local drill on PG 16:
  3 executions / 12 raw events / 4 audit rows restored, counts match, chains valid
  (`docs/reports/pg-drill/`).
- **CI**: new `postgres` job with a `postgres:16-alpine` service — migrations + full test
  suite on PostgreSQL on every push/PR.

### Fixed
- **NUL/control characters in event ids now return 422** instead of crashing on
  PostgreSQL (psycopg rejects NUL in text columns → 500; SQLite silently stored it).
  `EventIn` validates `execution_external_id` and `event_id` for control characters.
- **Database URL handling**: `postgres://` and `postgresql://` URLs are routed through
  psycopg v3 automatically (`normalize_database_url`); PostgreSQL engines enable
  `pool_pre_ping`.
- Tests/docs: compliance CLI test uses the active database URL (works on both backends);
  `benchmarks/load_test.py` note no longer claims SQLite when run against PostgreSQL.

### Test results at 0.8.0
- SQLite: 151 backend tests pass (unchanged) + 20 TS SDK tests (19 unit + live skipped).
- PostgreSQL 16: 150 passed, 1 skipped (SQLite-only backup test), including the concurrency
  regression test; PG load probe chains valid; PG restore drill ok.

## [0.7.0] — 2026-12-31

### Added — TypeScript / Node SDK (`sdk-ts/`, `@aegistrace/sdk`)
- **Zero-dependency ESM SDK** (Node ≥ 18, built-in `fetch`/`node:crypto`) mirroring the
  Python SDK's event vocabulary and collector semantics: `init`, `withRun` / `startRun`,
  `step` (timed, records `duration_ms`, document refs, error type + hashed message),
  `recordStep`, `recordDocuments`, `declareDependency`, `recordOutput`, `pinPrompt`,
  `recordError`, `finish`, `childRun` (agent-to-agent parent linkage + shared trace),
  `trace` wrapper, `currentRun`.
- **CollectorClient**: buffered batches (`POST /api/v1/events/batch`, `X-API-Key`),
  retries with exponential backoff on transport/429/5xx, permanent 4xx dropped with a
  warning (no retry, no spool poisoning), JSONL spool + in-memory requeue on exhausted
  retries (`pending()` reports buffer + spool), bounded buffer, sink mode for tests.
- **Hash-by-default parity** (ADR-005): `canonicalJson`, `hashContent`, `documentRefs`
  match the Python SDK digests for strings/integers/booleans/null/objects (unit-tested
  against Python-computed vectors); raw content only with `captureContent: true`; error
  messages hashed, never sent.
- **Types**: hand-written `index.d.ts` for the full public API.
- **Tests** (`node --test`): 19 unit tests (redaction parity, transport retry/permanent
  4xx/spool recovery/sink/bounded buffer, run/step/child/error/sampling/capture semantics)
  plus a **live integration test** (env-gated) that ingests an execution into a running
  backend and asserts chains verify. Verified locally: 20/20 including live.
- **Examples**: runnable `examples/quickstart.mjs` (embedded sink) and adapter patterns
  for OpenAI Node, LangChain.js and the Vercel AI SDK (illustrative; need provider
  packages, not executed in CI).
- CI: new `sdk-ts` job (`node --test test/`) and a live TS SDK step in the e2e job.
- Console Integrations page lists the TypeScript/Node SDK; `SDK_GUIDE.md`,
  `INTEGRATIONS.md`, `sdk-ts/README.md` document usage and honest gaps.

### Test results at 0.7.0
- Backend suite unchanged at **151 passed** (no backend code changes; version bump).
- TypeScript SDK: **20/20** (19 unit + live test against a fresh backend; execution
  recorded as completed with trust_state UNKNOWN absent a baseline — by design).
- Playwright E2E **34/34** re-run on the v0.7 tree (rebuilt console with the new Integrations catalogue entry).

## [0.6.0] — 2026-12-31

### Fixed — critical: concurrent ingestion could corrupt the hash chains
- A new concurrent load probe (`benchmarks/load_test.py`) showed that with 8 parallel
  clients all requests succeeded (2,400 events) but chain verification failed afterwards:
  writers read the same tenant chain head before any write lock was taken (SQLite ignores
  `SELECT … FOR UPDATE` and pysqlite starts the transaction lazily), producing duplicate
  `chain_seq` values and broken `prev_hash` links (raw head seq 300 for 2,400 events).
- `evidence/chain.py::_locked_tenant` now flushes pending changes and issues a no-op
  `UPDATE tenants …` **before** reading the head, acquiring the write lock/row lock on
  SQLite and PostgreSQL, and refreshes the loaded tenant row (`populate_existing`).
  Re-run: 2,400 events, 0 errors, **raw + audit chains valid** (376 ev/s, p50 53 ms,
  p95 2.1 s — writers serialise on SQLite).
- SQLite engine: `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=30000`, connect
  `timeout=30` so concurrent writers queue instead of failing.
- Regression test `test_concurrency.py` (6 threads × 4 batches, barrier-synchronised):
  all sequence numbers unique and contiguous, both chains verify.
- Docs update: the v0.5 first fix attempt refreshed the tenant row without flushing pending
  edits, which discarded unflushed org/plan/retention changes (caught by 8 existing tests);
  final version flushes before locking.

### Added — evidence anchoring primitive
- **Signed chain-head checkpoints**: `GET /api/v1/evidence/chain/checkpoint` returns an
  in-toto Statement v1 (`…/attestations/chain-checkpoint/v1`, subject digest over the
  tenant's raw/audit chain heads + floors) wrapped in a DSSE envelope signed by the active
  signing key. `scripts/anchor_checkpoints.py capture` appends checkpoints to a JSONL anchor
  file; `verify` checks signatures, statement shape, subject digest, tenant consistency and
  non-decreasing chain sequences offline. Store anchors outside the DB (WORM/append-only)
  so later rewrites of rows + chain head become detectable.
- **Compliance report CLI** `scripts/compliance_report.py`: offline DB mode (`--tenant`,
  `--database-url`) or API mode (`--api-url`, `--api-key`, entitlement enforced), JSON or
  markdown, `--out FILE` — cron/scheduler friendly.

### Added — MFA gap closures
- **Admin reset-MFA** `POST /api/v1/users/{id}/mfa-reset`: clears TOTP + recovery codes,
  lifts lockout and revokes sessions; audited `user.mfa_reset`; guarded by two-person
  approval (`user.mfa_reset` kind) when `require_approvals` is enabled. Console Team table
  gains a "reset MFA" button (shows the approval id when approval is required).
- **TOTP replay prevention**: `users.totp_last_used_step` records the time-step of the last
  accepted TOTP code; replaying the same code is rejected (a code from a later step is
  accepted). `totp.verify_totp_step()` returns the matched step.
- Alembic migration `854c7eeb501f` (`users.totp_last_used_step`); zero drift.

### Added — load validation
- `benchmarks/load_test.py` (async httpx) + `docs/benchmarks/load-results.json`:
  8 workers × 15 batches × 20 events, 0 errors, chain valid after run;
  `BENCHMARK_METHODOLOGY.md` documents the probe and the SQLite caveat.

### Test results at 0.6.0
- **151 backend tests pass** (145 + 6 new: checkpoints 3 incl. offline anchor verify and
  compliance CLI, MFA 2 (replay, admin reset + approvals), concurrency 1).
- Browser E2E **34/34** on a fresh seeded stack (fixed a strict-mode locator flake in the
  test: the investigation note matches both the Notes list and the timeline event).
- Load probe: 2,400 events, 0 errors, chains valid.

## [0.5.0] — 2026-12-31

### Added — MFA, lockout and identity hardening
- **TOTP MFA** (RFC 6238, 6 digits, 30 s, ±1 step skew; stdlib implementation in
  `core/totp.py`): per-user enrollment (`POST /api/v1/auth/me/mfa/enroll` → secret +
  `otpauth://` URI shown once; `POST .../mfa/activate {code}` → 8 single-use recovery codes
  stored as SHA-256 hashes; `POST .../mfa/disable {password, code?}`). Password login now
  returns `401 {"detail": "totp_required"}` after a correct password when MFA is enabled and
  accepts `totp_code` or `recovery_code`; recovery codes are consumed exactly once; MFA
  enroll/activate/disable and MFA logins are audited. OIDC logins remain governed by the
  IdP's own MFA (local TOTP applies to password logins; documented).
- **Per-account lockout**: `AEGISTRACE_LOGIN_MAX_FAILURES` (default 8) failed
  password/MFA attempts lock the account for `AEGISTRACE_LOGIN_LOCKOUT_MINUTES` (default 15).
  Locked accounts get `423` only after a correct password (no account-state leak via
  wrong-password probes); counters commit before the 401 rollback; success clears them;
  an admin password reset lifts the lockout.
- **Shared login limiter**: the per-IP login/SSO-callback limiter now honours
  `AEGISTRACE_RATE_LIMIT_BACKEND=db` (shared fixed-window counters) in addition to the
  in-process bucket.
- **Retention cleanup for identity artefacts**: retention runs now delete console sessions
  that expired more than 30 days ago and expired OIDC state rows (reported as
  `deleted_sessions_total` / `expired_oidc_states`; dry-run reports candidates).
- Console: **My security · two-factor authentication** section in Administration (check
  account, enroll, activate with code, show recovery codes once, disable with password);
  login page prompts for the authentication code (TOTP or recovery code) when the backend
  answers `totp_required`.

### Fixed — console proxy
- **`DELETE` was missing from the console backend proxy** (`frontend/app/api/backend/[...path]/route.ts`)
  so admin DELETE actions (e.g. revoking a user session) failed from the UI. Added the
  DELETE handler and covered it in the browser E2E (admin lists and revokes a user session
  through the proxy).
- **Same-origin check** for state-changing console routes (`/api/backend/*`, `/api/session`,
  `/api/logout`): requests carrying a mismatching `Origin` header are rejected with 403
  (defence in depth on top of the SameSite=Lax cookie; non-browser clients without Origin
  are unaffected).

### Schema & docs
- Alembic migration `e2eeffe3ce5d` (users: totp_secret, totp_enabled, recovery_codes,
  failed_login_count, locked_until; server defaults so existing user rows upgrade cleanly);
  migration gate zero-drift.
- Version 0.5.0; `.env.example`, `API_REFERENCE.md`, `SECURITY.md`, `OPERATIONS.md`,
  `PRIVACY.md`, `SECURITY_ROADMAP.md`, `ENTERPRISE_GUIDE.md`, `ARCHITECTURE.md` updated.

### Test results at 0.5.0
- **145 backend tests pass** (140 + 5 new in `test_mfa.py`: RFC 6238 vectors + window,
  enroll/activate/login/recovery/disable, lockout incl. admin-reset unlock and expiry,
  shared login limiter with `db` backend, identity retention cleanup).
- Browser E2E: **34/34** checks (adds MFA enrollment via API, TOTP prompt + code login in
  the browser, admin session listing and `DELETE` revoke through the console proxy, revoked
  session rejected).
- `docs/reports/V0.5-REPORT.md` for gates and unverified list.

## [0.4.0] — 2026-12-31

### Added — human identity: users, sessions, SSO
- **Console users** (`users` table; scrypt password hashes with per-user salt via stdlib
  `hashlib.scrypt`, never logged/returned). Admin endpoints: `POST/GET /api/v1/users`,
  `PATCH /api/v1/users/{id}` (role/name/status; last-active-admin and self-disable guards),
  `POST /api/v1/users/{id}/password` (admin reset; returns a one-time generated password and
  revokes the user's sessions).
- **Server-side sessions** (`user_sessions` table): `POST /api/v1/auth/login` (email +
  password, generic 401 failures, login rate limit per client IP), `POST /api/v1/auth/logout`
  (revokes the calling session), `GET /api/v1/auth/me`, `GET /api/v1/auth/sessions` +
  `DELETE /api/v1/auth/sessions/{id}` (admin), `POST /api/v1/auth/me/password` (self-service
  change; revokes other sessions). Session tokens (`ats_…`) are stored as SHA-256, expire
  after `AEGISTRACE_SESSION_TTL_HOURS` (default 12), and are accepted anywhere an API key is
  accepted (`X-API-Key` or `Authorization: Bearer`); RBAC uses the user's current role, so
  role changes and disabling take effect immediately. API keys remain for machines/agents.
- **OIDC SSO** (Enterprise plan, `sso` entitlement now enforced): authorization-code flow
  with PKCE (S256), single-use DB-backed state + nonce, discovery/JWKS caching, ID-token
  verification (RS256/ES256 only; iss/aud/exp/nbf/nonce checks) without a third-party JWT
  library. Endpoints: `GET /api/v1/auth/oidc/config`, `GET /api/v1/auth/oidc/start`,
  `POST /api/v1/auth/oidc/callback`. Optional email-domain allow-list, email-verified
  requirement, JIT provisioning into the deployment's oldest tenant with a configurable
  default role. Existing users keep their local role; identity subject mismatch rejected.
- Console: login page now has API key / Email+password tabs and an SSO button (shown only
  when OIDC is configured); `POST /api/session` accepts `{email,password}`; logout revokes
  the server-side session. Administration adds **Team · console users** (create, role change,
  enable/disable, reset password) and **Active user sessions** (revoke).
- Two-person approvals now bind to the requester's user id as well as API key id (session
  users cannot self-approve their own requests).

### Added — execution explorer & project/environment overview
- **Execution Explorer filters**: `/app/executions` supports server-side filters for
  `agent_ref`, `trust_state`, `status`, `environment`, `project` with a filter form, active
  filter summary and clear link.
- **`GET /api/v1/projects`** — executions grouped by (project, environment) with trust-state
  breakdown and last activity; shown as a **Projects & environments** card on the Reports page
  and the Environment column in the executions table. Added `projects` to the console proxy
  allow-list.

### Schema & docs
- Alembic migration `586c804679cd` (users, user_sessions, oidc_states); migration gate stays
  zero-drift from legacy v0.1 rows.
- Version 0.4.0 (backend, SDK, console, SBOM generator); `.env.example` documents session,
  login-limit and OIDC settings; `API_REFERENCE.md`, `ARCHITECTURE.md`, `SECURITY.md`,
  `OPERATIONS.md`, `COMMERCIAL_EDITION.md`, `SECURITY_ROADMAP.md`, `PRIVACY.md`,
  `ENTERPRISE_GUIDE.md` updated.

### Test results at 0.4.0
- **140 backend tests pass** (128 + 12 new: identity 5, OIDC 6, projects overview 1).
  OIDC flow verified against a local stub IdP (RS256 and ES256 unit coverage, PKCE verifier
  check, state replay rejection, nonce/audience/issuer/expiry rejections, entitlement and
  domain gating).
- Browser E2E: **26/26** checks (adds password login, console session browsing, logout
  redirect, generic wrong-password error).
- `docs/reports/V0.4-REPORT.md` for the full gate table and unverified list.

## [0.3.0] — 2026-12-31

### Added — enterprise governance
- **Two-person approvals** for high-risk admin actions (`execution.erase`, `api-key
  revoke/rotate`, `signing-key rotate/revoke`, `policy.update`, `retention.run` when
  enforcing). Enable per tenant (`PUT /api/v1/org {"require_approvals": true}`, global
  default `AEGISTRACE_REQUIRE_APPROVALS`). Guarded calls without an approved
  `approval_id` return **202** with the approval request; a *different* admin key decides
  (`POST /api/v1/approvals/{id}/decide`); approvals bind to the canonical payload hash and
  are single-use (CONSUMED). Endpoints: `POST/GET /api/v1/approvals`,
  `GET /api/v1/approvals/{id}`, `POST .../decide`. Admin console shows the pending queue.
- **Plan switch hook** `POST /api/v1/admin/plan` (admin, audited) — billing-ready edition
  switch (community/professional/enterprise) without payment processing.
- **Compliance reports** `GET /api/v1/reports/compliance?days=&format=json|markdown`
  (entitlement `compliance_reports` → professional/enterprise; 402 otherwise):
  usage totals, executions by trust state, detections, incidents, investigations,
  certificates, signing-key registry, chain verification at generation time, capabilities,
  limitations and a self-attestation disclaimer.
- **AI component inventory / ML-BOM** `GET /api/v1/inventory` and
  `GET /api/v1/inventory/cyclonedx` (CycloneDX 1.5, typed components + SHA-256 hashes +
  trust-state properties); **usage CSV export** `GET /api/v1/usage/export`.
- Console: **Reports & inventory** page (report cards, markdown report, inventory table,
  plan-gated upgrade notice) and **Integrations** page (SDK catalog with honest
  stub-verified/live-unverified status + observed agent health from executions).

### Added — evidence & supply-chain standards
- **DSSE envelope support** (Dead Simple Signing Envelope, PAE): certificates record a
  second DSSE signature over the in-toto statement and are exported with `dsse_envelope`
  (`GET /api/v1/certificates/{serial}`, `/verify`); evidence bundles carry
  `attestation.dsse`; SDK verifier verifies DSSE (`verify_dsse_envelope`) and the CLI adds
  `aegistrace-verify dsse <envelope> --public-key <pem>`. Existing canonical-JSON
  signatures and older certificates remain valid.
- **Release manifest signing** `scripts/sign_release.py` — in-toto Statement v1 + DSSE over
  a manifest of SBOM/benchmark artefact digests + commit id; verifiable offline with the CLI.
- **Backup / restore / verify tooling** `scripts/backup_restore.py` (SQLite online backup,
  manifest SHA-256, optional key-dir copy, restore with digest check, `--verify-chains`
  integrity check) with an automated restore drill test.

### Added — optional AI-assisted investigation
- `POST /api/v1/investigations/{id}/ai-summary` — operator/admin only; disabled unless
  `AEGISTRACE_AI_SUMMARY_ENDPOINT` (+ API key) is configured (409 otherwise). Sends only a
  trimmed view of the tenant's own deterministic report to an OpenAI-compatible model;
  output is labelled `ai_generated: true`, stored with evidence refs, audited, and framed as
  interpretation, not evidence. Provider failures → 502. Console section on the
  investigation detail page.

### Added — platform hardening
- **Shared DB rate-limit backend** (`AEGISTRACE_RATE_LIMIT_BACKEND=db`): fixed-window
  counters in `rate_limit_counters` with atomic UPSERT, safe across instances; in-process
  token bucket remains the default; falls back to memory on counter errors.
- **Request & trace context**: W3C `traceparent` parsing/generation, `X-Request-ID`
  propagation, one structured access log line per request, optional JSON logging
  (`AEGISTRACE_LOG_JSON`), `core/logging.py` (`JsonFormatter`, contextvars).
- **Hardening test batch** (`test_hardening.py`): malformed JSON/content-type, oversized
  batches, unknown kinds, traversal/injection-shaped ids and query params, script-markup
  stored as JSON, auth header edge cases, role denial matrix for admin surfaces.
- Alembic migration `48b4a4b4fc8f` (pending_actions, rate_limit_counters, certificates.
  dsse_signature, investigations.ai_summary); migration gate still zero-drift.

### Changed
- Version 0.3.0 (backend, SDK, console, SBOM generator).
- Console proxy allow-list extended (`approvals`, `reports`, `inventory`).
- Admin console: `require_approvals` toggle, plan selector, pending-approvals panel.
- OpenAI-compatible AI summary config documented in `.env.example`.

### Test results at 0.3.0
- **128 backend tests pass** (104 from 0.2.0 + 24 new: governance 4, reports 3, AI summary 3,
  platform 4, hardening 8, backup/restore 1, release manifest 1). See
  `docs/reports/V0.3-REPORT.md`.
- Browser E2E: 19/19 checks (13 console pages incl. Reports & Integrations).

## [0.2.0] — 2026-12-31

### Added — runtime detection engine
- 12 versioned rules (`AT-D001..D012`): prompt-injection indicators, tool misuse, suspicious
  MCP activity, dependency substitution, unexpected model routing, unexpected data access,
  exfiltration indicator, privilege-boundary indicator, compromised integration in use,
  repeated identical fingerprint (replay), agent behaviour deviation, policy-bypass flags.
- Each finding records `severity`, `confidence`, `basis` (`observed` vs `inferred`), evidence,
  rule id/version; deduplicated by fingerprint; operator feedback loop
  (`acknowledged|false_positive|resolved|open`, audited); optional trust enforcement via
  policy (`enforce_detections`, `detection_min_confidence`).
- API: `/api/v1/detections`, `/detections/summary`, `/detections/{id}`, `/detections/{id}/feedback`,
  `/security/summary`; console Security Centre page.

### Added — blast radius & investigations
- `GET /api/v1/impact/components/{id}`: confirmed vs possible exposure, dependent components
  (declared `DEPENDS_ON`, confidence 0.8/hop), temporal exposure window, outputs, certificates,
  affected users, remediation, limitations.
- `GET /api/v1/graph/traverse` forward/backward with per-hop confidence/basis;
  `GET /api/v1/executions/{id}/lineage`; `component.dependency` event + `declare_dependency`.
- Investigation workspace: cases with root component, notes, merged timeline, deterministic
  report generation (`/api/v1/investigations...`); console pages + detail view.

### Added — cryptographic evidence & key lifecycle
- Per-tenant hash chains for raw events and audit rows (`chain_seq`, `prev_hash`,
  `entry_hash`; tenant heads; floor anchor for retention; erasure log for authorised gaps);
  verification endpoints `/api/v1/evidence/chain/verify`, `/api/v1/audit/verify`.
- Signing-key registry (`signing_keys`): rotate (retire) + revoke; certificate verification
  resolves keys by `key_id`; revoked keys invalidate their certificates; public keys served at
  unauthenticated `/api/v1/keys/public`.
- Evidence bundles: `GET /api/v1/executions/{id}/evidence` returns a signed self-contained
  bundle (execution, chained events, deviations, detections, decisions, outputs, certificate,
  signer key, attestation).
- SDK offline verifier + CLI `aegistrace-verify` (`certificate`, `bundle`), `aegistrace[verify]` extra.

### Added — enterprise administration
- API-key lifecycle: list, rotate (link old→new, revoke old), revoke, optional expiry,
  `last_used_at`, last-active-admin-key guard.
- Org settings (`GET/PUT /api/v1/org`): name, per-tenant retention, per-tenant content opt-in;
  plan entitlements module (`community`/`professional`/`enterprise`), `GET /api/v1/entitlements`.
- Usage metering (`usage_daily`, `GET /api/v1/usage`) with events/executions/outputs/
  detections/certificates counters.
- Policy revisions (`policy_revisions`, `GET /policies/{id}/revisions`) + dry-run simulator
  (`POST /policies/{id}/test`); policy validation extended.
- Retention enforcement (`POST /api/v1/admin/retention/run`, dry-run supported) and erasure
  (`DELETE /api/v1/executions/{id}`) with audit + erasure log.
- Console Administration page (org, keys, usage, retention, audit).

### Added — ingestion v2
- Event envelope: `event_id` (tenant-scoped idempotency), `schema_version`, `ts` validation
  (future skew rejection), per-event savepoint isolation via `?on_error=continue`.
- Async ingestion queue: `AEGISTRACE_INGEST_ASYNC=true` → 202 `job_id`, backpressure 503,
  in-process worker thread and standalone `python -m backend.app.collect.worker` (atomic claims).
- Environment/project/trace/parent fields on executions; environment-aware baseline
  selection; execution list filters; `user_ref` stored for blast radius.
- `overview` endpoint rewritten with SQL aggregates (no unbounded table loads).

### Added — SDK v0.2
- Async `@trace`, async step context manager, duration + exception metadata capture.
- Child runs (`child_run`) with parent linkage and shared trace id; `declare_dependency`;
  `record_error`.
- Sampling (`sample_rate`), retries with exponential backoff, JSONL spool for offline
  buffering, optional background flush, `__version__`.
- New integrations: Google Gemini, Azure OpenAI, AWS Bedrock, Hugging Face, LiteLLM,
  LangChain callback handler, LlamaIndex callback handler; OpenAI/Anthropic async + streaming.
- Canonical hashing aligned with backend (`hash_content` for dict/list now matches backend).

### Fixed
- `demo/killer_demo.py` external mode no longer overrides `AEGISTRACE_BOOTSTRAP_KEY`.
- `frontend/scripts/ui-shots.mjs` no longer ships a default key fallback.
- Removed unused imports/variables across backend/sdk (ruff gate extended).
- SDK dict hashing mismatch vs backend canonical JSON (see above).

### Changed
- Database migration `d813ad131de1` (new tables/columns, legacy-row defaults); CI gate
  `scripts/check_migrations.py`.
- CI: migration gate, DetectionBench, bandit (medium+), secret scan, SBOM artifact,
  informational `pip-audit` job, Playwright E2E job (login → 11 pages → detection triage →
  investigation + note via UI).
- Browser E2E test `frontend/tests/e2e.mjs` (`npm run e2e`); verified locally 17/17.
- `docs/` restructured: 22 root documents + compliance/business packs; `Makefile`, `.env.example`.

### Test / benchmark results at release
- 104 backend tests pass (48 baseline + 56 new; see `docs/reports/V0.2-REPORT.md`).
- AttackBench (deviation engine): 14/14 attacks, 3/3 benign, P=R=1.0.
- DetectionBench: 12/12 attacks, 4/4 benign, P=R=1.0 (fixture/detector co-authorship caveat).
- Migration upgrade from v0.1 + zero schema drift verified.

## [0.1.0] — 2026-09-12 (first milestone)

- Core thesis chain: provenance ingestion, causal graph, expected-vs-observed deviations,
  trust propagation, quarantine/recovery/re-certification, Ed25519 in-toto certificates.
- Python SDK with `@trace`, steps, OpenAI/Anthropic/MCP/RAG/tools adapters, embedded sink.
- Next.js "Ledger" console (overview, executions, graph, components, incidents, certificates,
  AttackBench, settings), landing page, API-key login.
- AttackBench (14 attacks + 3 benign), baseline comparison, perf harness; Alembic initial
  migration; CI; threat model, architecture, research and ADR docs; final audit (2 HIGH +
  10 MED fixed, 9 LOW tracked).
