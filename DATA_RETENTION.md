# Data Retention & Deletion

## What is stored

- **Raw events** (`raw_events`): sanitized event envelopes (content hashed by default),
  hash-chained per tenant. This is the replayable source of truth.
- **Derived state**: executions, steps, edges, outputs (digests), components, baselines,
  integrity events, trust decisions, detections, incidents, certificates, investigations,
  notes, audit rows, usage counters, ingest jobs, erasure log, signing-key registry.
- Content is *not* stored unless the operator explicitly enables raw content
  (`AEGISTRACE_ALLOW_CONTENT=true` or tenant `allow_content`).

## Retention policy

- Global default: `AEGISTRACE_RETENTION_DAYS` (365).
- Per-tenant override: `PUT /api/v1/org {"retention_days": N}` (bounded by plan limit:
  community 365, professional 730, enterprise 3650).
- **Enforcement** deletes raw events whose `received_at` is older than the cutoff, from the
  front of the per-tenant hash chain, and advances the tenant floor anchor
  (`event_chain_floor_seq`, `event_chain_floor_hash`) so the retained suffix remains
  verifiable. It records an audit row (`retention.enforced`) with the cutoff and count.
- **Derived identity artefacts**: expired `oidc_states` rows, expired `webauthn_challenges`
  rows (5-minute TTL) and expired `saml_states` rows (request ids + 24 h assertion-replay
  markers), plus console sessions expired more than 30 days ago, are removed by the retention
  job (`expired_oidc_states`, `expired_webauthn_challenges`, `expired_saml_states` in the
  response). Live rows are preserved. `user_passkeys` credentials are not auto-pruned.
- Derived records (executions, outputs, certificates, decisions, detections) are **not**
  deleted by retention: evidence integrity for investigations outranks storage savings.
- Run: `POST /api/v1/admin/retention/run?dry_run=true` first (reports candidate counts
  without deleting), then `dry_run=false`, or schedule the Python helper
  `backend.app.maintenance.retention.run_retention_job()`.

### Chain behaviour after deletion

- **Retention** deletes a prefix; verification starts from the floor anchor — still valid.
- **Erasure** deletes middle rows; sequence numbers are recorded in `erasure_log` and
  verification accepts gaps only for those exact numbers. Tail deletions are accepted only
  when the trailing range is covered by recorded erasures.

## Erasure workflow (GDPR Art. 17 / India DPDP deletion request)

`DELETE /api/v1/executions/{id_or_external_id}?reason=...` (admin only, audited):

1. Deletes the execution's raw events, outputs, edges, integrity events, detections, trust
   decisions, certificates, quarantine actions and the execution itself.
2. Writes an `erasure_log` row (target ref, erased event seqs, counts, actor, reason) and an
   audit row (`execution.erased`).
3. Returns counts per table. The execution id no longer resolves (404).

What is **not** erased automatically: incident evidence JSON written earlier (it references
execution ids and may include step summaries), audit rows (legal record of the erasure
itself), and usage counters. If your policy requires scrubbing incident payloads, update the
incident record as a separate admin action (not automated in 0.2) and document it.

## Backup and legal hold

- Backups retain erased/deleted rows until the backup expires — document your backup
  retention and avoid restoring erased records into production.
- For litigation holds, disable retention enforcement for the tenant
  (raise `retention_days` within plan limits or pause the job) and preserve evidence bundles
  externally; bundles are self-contained and verifiable offline.

## Verification checklist

- [ ] `GET /api/v1/evidence/chain/verify` → `valid: true` after retention/erasure runs.
- [ ] `POST /api/v1/admin/retention/run?dry_run=true` before enforcing.
- [ ] Confirm `erasure_log` and audit rows exist for every erasure.
- [ ] Retention override respects plan limits (402 otherwise).
