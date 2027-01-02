# AegisTrace Operations Guide

## 1. Health and observability

| Endpoint | Purpose |
|---|---|
| `GET /healthz` | liveness + version |
| `GET /readyz` | DB connectivity (`SELECT 1`) + signing-key readiness, 503 when not ready; returns `key_id` |
| `GET /metrics` | Prometheus text (requires admin API key): counters, bounded HTTP p50/p95 latency gauges, `aegistrace_ingest_queue_depth`, `aegistrace_pending_approvals` |

Counters emitted: `events_ingested`, `events_queued`, `components_compromised`,
`api_keys_rotated`, `detection_feedback`, `executions_erased`, `http_requests_total`,
`http_requests_errors_total`; latency gauges `http_duration_ms_<2xx|4xx|5xx>_p50_ms` and
`_p95_ms`. Buckets are bounded (512 samples per status class).

Every response carries `X-Request-ID` and a W3C `traceparent` (inbound traceparent is
honoured). One structured access log line per request is emitted by the `aegistrace`
logger (path excluded: `/healthz`, `/readyz`); set `AEGISTRACE_LOG_JSON=true` for JSON
lines including `request_id`, `trace_id`, `span_id`, `method`, `path`, `status`,
`duration_ms`. Optional OpenTelemetry OTLP export is described in §8.
Structured logging is intentionally minimal (stdlib logging, `aegistrace.*` loggers); wire to
your collector via stdout, or enable the OTLP exporter (§8).

Recommended alerts:
- queue depth > 80% of `AEGISTRACE_INGEST_QUEUE_MAX` for 5 min;
- ingestion 5xx rate > 1%;
- `/readyz` failing;
- `/api/v1/evidence/chain/verify` returning `valid=false` (run it on a schedule and alert);
- spike in `detections` with `severity=critical` or unresolved incidents.

## 2. Background jobs

| Job | How | Cadence |
|---|---|---|
| Retention enforcement | `POST /api/v1/admin/retention/run` (admin) or `python -c "from backend.app.maintenance.retention import run_retention_job as r; print(r())"` | daily |
| Chain verification | `GET /api/v1/evidence/chain/verify` (read) | hourly/daily |
| Queue workers | `python -m backend.app.collect.worker` when `INGEST_ASYNC=true` | continuous |
| Backups | `pg_dump` / SQLite file copy + key volume snapshot | per policy |

## 3. Runbook: suspected compromised component

1. `GET /api/v1/components?kind=...` → find the component id.
2. `POST /api/v1/components/{id}/trust` with `{"state":"COMPROMISED","reason":"..."}`.
   This invalidates dependent executions, quarantines outputs, revokes certificates and
   opens an incident with hop-by-hop evidence.
3. `GET /api/v1/impact/components/{id}` for confirmed/possible exposure, outputs,
   certificates and remediation steps (optionally `?since=` to bound the window).
4. Open an investigation (`POST /api/v1/investigations` with `root_component_id`), add
   notes, generate the report (`POST .../report`) — deterministic from stored evidence.
5. Export evidence bundles (`GET /api/v1/executions/{id}/evidence`) and verify offline with
   `aegistrace-verify bundle ...`.
6. Remediate, then recover (`state: TRUSTED`, optionally `new_digest`), re-run workloads
   with `rerun_of=<affected external id>` to obtain `RE-CERTIFIED` verdicts.

## 4. Runbook: signing-key rotation

1. `POST /api/v1/keys/rotate` (admin). Response contains the new `key_id` and its public
   PEM; the previous active key becomes `retired` and old certificates keep verifying.
2. Distribute the new public key (it is also on `GET /api/v1/keys/public`).
3. If the old key is suspected compromised: `POST /api/v1/keys/{old_key_id}/revoke`
   `{ "reason": "..." }` — every certificate signed by it now fails verification. Rotate the
   active key first (active keys cannot be revoked directly).
4. Confirm `GET /api/v1/certificates` shows the new key on newly issued certificates.

Key files live next to `AEGISTRACE_SIGNING_KEY_PATH` (`<key_id>.pem` for rotated keys).
Back up the key directory separately from the database, restrict filesystem access
(0600/ACL), and never paste key material into tickets or chat.

## 5. Runbook: hash-chain verification failure

`valid=false` with `entry_hash mismatch` means a raw event or audit row was modified; a
`sequence gap` not covered by `erasure_log` means rows were deleted. Triage:
1. Confirm no active erasure/retention job explains it (check `erasure_log`, audit rows
   `execution.erased`, `retention.enforced`).
2. Treat the affected records as untrusted; restore from the last verified backup if
   available and re-run verification.
3. Preserve logs and evidence bundles before any remediation; do not "repair" hashes.

## 6. Rate limits and capacity

- Built-in limiter: token bucket per API key, in-process, refills `RATE_LIMIT_PER_MINUTE`
  (default 600/min), map capped at 10k buckets (evicts oldest ~10% instead of clearing all,
  preserving active clients' limits; see v0.9).
- Multi-instance: set `AEGISTRACE_RATE_LIMIT_BACKEND=db` for shared fixed-window counters
  (`rate_limit_counters` table; one-minute windows, atomic UPSERT, old windows cleaned up).
  The fixed window permits up to N requests per minute with no burst carry-over; it falls
  back to the in-process limiter if the counter table errors.
- Batch limits: max 1000 events per request; output `limit` caps at 200 (executions) /
  500 (lists); graph traversal depth caps at 10.
- Measured local performance (SQLite, single process, see `docs/benchmarks/perf-results.json`):
  ~187 events/s ingestion with hash chaining + detections; 200-execution compromise
  propagation ~200 ms; impact query ~75 ms. Re-run `benchmarks/perf_benchmark.py` on your
  hardware; treat as regression signal, not a capacity promise.

## 6b. Console users, sessions and SSO

- Create users in Administration → Team, or `POST /api/v1/users` (admin). Omit the
  password to get a generated one shown once. Reset = new generated password + all the
  user's sessions revoked.
- Sessions (`ats_…`) live `AEGISTRACE_SESSION_TTL_HOURS` (default 12h). Logout revokes
  the calling session; admins can list/revoke sessions. `AEGISTRACE_LOGIN_RATE_LIMIT_PER_MINUTE`
  (default 20/min per client IP) covers password login and the OIDC callback.
- OIDC: set `AEGISTRACE_OIDC_ISSUER`, `_CLIENT_ID`, `_CLIENT_SECRET`, `_REDIRECT_URI`
  (must match the console route `…/api/oidc/callback`), optionally `_ALLOWED_DOMAINS`,
  `_AUTO_PROVISION`, `_DEFAULT_ROLE`. The tenant must be on the Enterprise plan (the
  callback returns 402 otherwise). Discovery/JWKS are cached 5 minutes per instance.
  Verify first against your real IdP — only a local stub is covered by tests.
- MFA: a signed-in user enables TOTP under Administration → My security (or via
  `/auth/me/mfa/*`). Sign-ins then need a TOTP or one of the recovery codes (each code is
  single-use). Lost device with no recovery code: an admin calls
  `POST /api/v1/users/{id}/mfa-reset` (audited; approval-guarded when `require_approvals`)
  which clears MFA, lifts lockout and revokes the user's sessions, after which they sign in
  with their password and re-enroll. Sessions are also revoked if a password is reset, but
  a password reset alone does not clear MFA.
- Lockout: `AEGISTRACE_LOGIN_MAX_FAILURES` (8) failures → locked for
  `AEGISTRACE_LOGIN_LOCKOUT_MINUTES` (15). An admin password reset lifts the lockout.
- Retention also deletes sessions expired >30 days ago and expired OIDC states; see
  `deleted_sessions_total` / `expired_oidc_states` in the retention run result.
- External anchoring: capture signed chain-head checkpoints on a schedule and store them
  outside the database (append-only/WORM bucket), e.g. cron:
  `python scripts/anchor_checkpoints.py capture --api-url $URL --api-key $KEY --out /anchors/$TENANT.jsonl`.
  Verify offline any time: `python scripts/anchor_checkpoints.py verify --file … \
  --public-key operator.pem`. A later DB rewrite contradicts the anchored sequence.
- Scheduled compliance reports: `python scripts/compliance_report.py --tenant local --days 30 \
  --format markdown --out reports/compliance-$(date +%F).md` (offline DB) or `--api-url/--api-key`
  (API mode, plan entitlement enforced).
- Concurrency: chain appends serialise per tenant; SQLite runs WAL + 30 s busy timeout so
  writers queue. A concurrent load probe is in `benchmarks/load_test.py` (see
  `BENCHMARK_METHODOLOGY.md`); its multi-second p95 tail on SQLite is expected.
- PostgreSQL: install `psycopg[binary]` (`pip install -e "./backend[postgres]"`); plain
  `postgresql://` URLs are routed to psycopg v3 automatically. Run migrations on PostgreSQL
  with `cd backend && AEGISTRACE_DATABASE_URL=… python -m alembic -c alembic.ini upgrade head`
  (validated on PG 16). Logical backup drill: `python scripts/pg_restore_drill.py
  --database-url postgresql+psycopg://… --out backups/pg [--docker-container NAME]`.
  Run the test suite against PostgreSQL with `AEGISTRACE_TEST_DATABASE_URL=postgresql+psycopg://… pytest backend/tests -q`
  (150 passed + 1 SQLite-only backup test skipped).

## 7. Upgrading

1. Back up DB + keys.
2. `alembic upgrade head` (or start the service; `create_all` adds missing tables for
   dev, but production should use Alembic).
3. Verify `/readyz`, run `pytest backend/tests -q` in CI, run
   `python scripts/check_migrations.py`.
4. After upgrade, call `GET /api/v1/evidence/chain/verify` — v0.1 rows predate hash
   chaining (null `chain_seq`); the chain verifies the v0.2+ suffix, starting at seq 1.

## 8. OpenTelemetry export (OTLP/HTTP JSON, opt-in)

The backend can push HTTP traces and metrics to any OTLP/HTTP collector with **zero new
dependencies**: the exporter (`backend/app/observability/otel.py`) is a small in-process
OTLP/HTTP JSON client built on `httpx` — it is *not* the OpenTelemetry SDK. Export is
completely off unless an endpoint is configured (no background task, no network calls,
`app.state.otel_exporter` stays `None`).

| Env var | Default | Purpose |
|---|---|---|
| `AEGISTRACE_OTEL_ENDPOINT` | unset → disabled | OTLP/HTTP base URL, e.g. `https://collector:4318` (plain `http://` only on a trusted loopback/private network); exports go to `{endpoint}/v1/metrics` and `{endpoint}/v1/traces`. Do not put credentials in the URL — use `AEGISTRACE_OTEL_HEADERS` |
| `AEGISTRACE_OTEL_SERVICE_NAME` | `aegistrace` | `service.name` resource attribute |
| `AEGISTRACE_OTEL_EXPORT_INTERVAL_SECONDS` | `15.0` | background flush cadence (clamped to 0.05 s – 3600 s) |
| `AEGISTRACE_OTEL_HEADERS` | `{}` | JSON object of extra request headers sent to the collector (auth tokens, org/tenant routing) |
| `AEGISTRACE_OTEL_MAX_BUFFER` | `2000` | bounded in-memory span buffer; oldest spans are dropped when full |

```bash
export AEGISTRACE_OTEL_ENDPOINT=https://collector:4318
export AEGISTRACE_OTEL_SERVICE_NAME=aegistrace-prod
export AEGISTRACE_OTEL_EXPORT_INTERVAL_SECONDS=15
export AEGISTRACE_OTEL_HEADERS='{"Authorization": "Bearer <collector-token>", "X-Scope-OrgID": "tenant-a"}'
```

Collector authentication belongs in `AEGISTRACE_OTEL_HEADERS`. If the endpoint is not
`https://` while headers are configured, the backend logs a startup warning because those
headers (tokens) would travel in plaintext. Credentials embedded in the endpoint URL
(`https://user:pass@…`) are stripped from every log line (`sanitize_endpoint`) but are still
used for requests — prefer headers instead.

What is exported — every request is `Content-Type: application/json`, carries the configured
`AEGISTRACE_OTEL_HEADERS`, uses a 3 s timeout and a resource with `service.name` /
`service.version` (+ `telemetry.sdk.name=aegistrace-otel`); the instrumentation scope is
`{name: "aegistrace", version: <app VERSION>}`:

- **Metrics** — `POST {endpoint}/v1/metrics` (`resourceMetrics[0].scopeMetrics[0].metrics[]`):
  - `aegistrace_http_requests_total`, `aegistrace_http_requests_errors_total` — cumulative,
    monotonic sums (`sum.dataPoints[].asDouble` with `startTimeUnixNano` / `timeUnixNano`).
    Both series are always exported (`0.0` until first observed) so collector alert rules
    always have a series; errors count unhandled exceptions only.
  - every other in-process `/metrics` counter with the same `aegistrace_` prefix
    (`aegistrace_events_ingested`, `aegistrace_events_queued`,
    `aegistrace_components_compromised`, `aegistrace_api_keys_rotated`,
    `aegistrace_detection_feedback`, `aegistrace_executions_erased`), once present.
  - `aegistrace_http_duration_ms_<2xx|4xx|5xx>_p50_ms` and `..._p95_ms` — gauges
    (`gauge.dataPoints[]`, unit `ms`), same percentiles and 512-sample window as `/metrics`;
    a status class appears once it has samples.
- **Traces** — `POST {endpoint}/v1/traces` (`resourceSpans[0].scopeSpans[0].spans[]`): one
  server span per HTTP request named `HTTP <METHOD>`, `kind: 2`. `traceId` is the W3C trace id
  also returned in the `traceparent` response header (an inbound `traceparent` is honoured and
  its span id becomes `parentSpanId`); `spanId` matches the `traceparent` span id. Attributes:
  `http.request.method`, `http.route` (matched route template, when resolved), `url.path`
  (truncated to 1024 characters — long request paths cannot amplify memory in the span
  buffer), `http.response.status_code`. `status.code` is `ERROR (2)` for 5xx responses and `OK (1)`
  otherwise. Spans for `/healthz`, `/readyz` and `/metrics` are never exported.

How it works: the `request_context` middleware only appends the span to a bounded in-memory
buffer — the request path never blocks on the network. A background asyncio task started in
the lifespan flushes buffered spans plus the current `Metrics.snapshot()` every
`AEGISTRACE_OTEL_EXPORT_INTERVAL_SECONDS`; on shutdown the task is cancelled and one final
flush runs. Delivery is best-effort: collector errors (connection refused, timeout, HTTP
4xx/5xx) are logged at debug level and dropped — they never reach request handling. Dropped
spans (buffer overflow or failed POST) are lost; only `otel_exporter.dropped_spans` counts
buffer drops.

Limitations:
- OTLP/HTTP with JSON encoding only — no gRPC (`:4317`) and no protobuf; point the endpoint at
  the collector's HTTP/JSON receiver (default `:4318`).
- Not a full OpenTelemetry SDK: no retry queue, no sampling, no baggage, no DB/client spans,
  no exemplars — just HTTP server spans and the counters/gauges above.
- Metrics are the single-instance, in-process `/metrics` values. Each backend instance exports
  its own copy; aggregate in the collector or scrape `/metrics` for cluster-wide views.
- Best-effort, in-memory only: a crash, restart or failed POST loses buffered spans (and
  cumulative sums restart from the exporter's start time).
- No outbound trace-context propagation is added to downstream HTTP calls.
- Spans are recorded for all non-probe requests, including unauthenticated 401/404s; the
  buffer is bounded by count (`AEGISTRACE_OTEL_MAX_BUFFER`) and each `url.path` by 1024
  characters, so the worst-case buffered payload is bounded.

## WebAuthn / passkeys (v0.11.0)

- Config: `AEGISTRACE_WEBAUTHN_RP_ID` (defaults to the request host name), `AEGISTRACE_WEBAUTHN_RP_NAME` (default `AegisTrace`), `AEGISTRACE_WEBAUTHN_ORIGIN` (expected browser origin, e.g. `https://console.example.com`; defaults from request scheme/host).
- Endpoints: `GET /api/v1/auth/webauthn/config`, `POST /api/v1/auth/webauthn/register/options` + `/verify` (requires signed-in session), `GET/DELETE /api/v1/auth/webauthn/passkeys[/{id}]`, `POST /api/v1/auth/webauthn/login/options` + `/verify` (returns a normal `ats_...` session).
- Challenges are single-use rows in `webauthn_challenges` with a 5-minute TTL; the sign counter stored on `user_passkeys` rejects backwards counters (cloned authenticator).
- Limitation: passkey enrollment/login is API-only in v0.11.0 (no console UI yet).

## SAML 2.0 SSO (v0.11.0)

- Enable with `AEGISTRACE_SAML_ENABLED=true` plus `AEGISTRACE_SAML_IDP_ENTITY_ID`, `AEGISTRACE_SAML_IDP_SSO_URL`, `AEGISTRACE_SAML_IDP_X509_CERT` (IdP signing cert PEM). SP identity: `AEGISTRACE_SAML_SP_ENTITY_ID`, `AEGISTRACE_SAML_ACS_URL` (`POST .../api/v1/auth/saml/acs`).
- Optional: `AEGISTRACE_SAML_ALLOWED_DOMAINS`, `AEGISTRACE_SAML_AUTO_PROVISION` (default true), `AEGISTRACE_SAML_DEFAULT_ROLE` (default `viewer`), `AEGISTRACE_SAML_CLOCK_SKEW_SECONDS` (default 120).
- Responses must carry an enveloped XML signature verifiable against the configured IdP cert (`signxml`); unsigned or wrongly-signed responses are rejected. Assertion IDs are single-use (replay rejected). Enterprise plan (`sso` entitlement) required for provisioning.
- SP metadata: `GET /api/v1/auth/saml/metadata`.

## SCIM 2.0 provisioning (v0.11.0)

- Enable with `AEGISTRACE_SCIM_ENABLED=true` and an Enterprise-plan tenant admin API key/session (`/scim/v2/*`).
- Users: `GET/POST /scim/v2/Users`, `GET/PATCH/DELETE /scim/v2/Users/{id}`; groups: `GET/POST /scim/v2/Groups`, `GET/DELETE /scim/v2/Groups/{id}`. PATCH/DELETE on users deactivates and revokes sessions.
- Limitation: groups are static membership lists (not mapped to RBAC roles); SCIM-provisioned users have no local password and are expected to sign in via SSO.

## Pluggable signer (v0.11.0)

- `AEGISTRACE_SIGNER_MODE=local` (default): file-backed Ed25519 key at `AEGISTRACE_SIGNING_KEY_PATH`.
- `AEGISTRACE_SIGNER_MODE=pem` or `external` with `AEGISTRACE_SIGNER_KEY_PEM`: the Ed25519 private key PEM is injected from a secret manager; it is never written to disk (`private_key_file` stays NULL in `signing_keys`, and the registry stores only the public PEM).
- External KMS / HSM / Sigstore adapters plug in through `backend.app.evidence.signer.make_external_signer(key_id=..., public_key_pem=..., sign_fn=...)` (or an equivalent object implementing `sign(payload)->bytes` and `public_key()`); no cloud KMS SDK is shipped in this release. Verification stays offline against the published public key (`aegistrace-verify dsse`).



## 9. OpenTelemetry span ingestion (OTLP/HTTP JSON, opt-in, v0.11.1)

The backend can *receive* OTLP/HTTP JSON traces at `POST /api/v1/ingest/otlp/v1/traces`
(tenant-scoped API key with ingest role) and map GenAI / MCP / tool / retrieval spans to
standard AegisTrace provenance events (one execution per trace, `step.ended` per relevant
span, hash-chained and verified like SDK telemetry). Disabled unless
`AEGISTRACE_OTEL_INGEST_ENABLED=true` (404 otherwise). Never sends content raw: prompt/
content-like attributes are stored as `sha256:` hashes only; scalars are bounded to 256
chars; max 500 spans per request. Span classification uses semantic-convention attributes:
`gen_ai.system` + `gen_ai.request.model` → `model`; `mcp.server.name`/`mcp.tool.name` → `mcp`;
`gen_ai.tool.name`/`tool.name` → `tool`; `retrieval.index`/`db.system` → `retrieval`.
