# Changelog

All notable changes to AegisTrace. Format based on Keep a Changelog; versioning follows semver.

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
