# AegisTrace — Threat Model (v0.9 summary)

Full per-plane STRIDE analysis: `docs/security/threat-model.md`. This root document records
the current implementation state and honest limitations. Classification: **[D]** designed /
mitigated, **[P]** partially mitigated, **[F]** future work, **[O]** out of scope.

## Assets

1. Provenance graph + raw events (tamper → false trust conclusions).
2. Certificates, signing keys, evidence bundles.
3. Trust states / decisions / detections / incidents.
4. API keys (impersonation, cross-tenant access).
5. Customer metadata captured by the SDK (confidentiality).
6. Availability of ingestion (blind the attestation).
7. Integrity of the hash chains (raw events + audit).

## v0.2 mitigations added

| Threat | Threat actor / vector | Status |
|---|---|---|
| Tamper with stored events/audit rows to hide activity | DB-level tampering (SQL injection, insider) | **[D]** per-tenant hash chains (`entry_hash` links to `prev_hash`; tenant-row head); verification endpoints + tests. Attacker must also rewrite the tenant head. |
| Forge certificates with a stolen retired key | key compromise | **[D]** key registry with rotate (retire) and revoke; revocation invalidates all certificates signed by that key; admin-only, audited. |
| Reuse bootstrap/admin key indefinitely | credential sprawl | **[D]** API-key rotation/revocation/expiry; last-admin-key guard; audit rows. |
| Replay captured events | stolen agent key | **[P]** `event_id` idempotency + `execution.started` dedupe + repeated-fingerprint detection (AT-D010, ≥3 identical runs). Per-event nonces/session binding remain [F]. |
| Withhold evidence to pass checks | instrumented app omits digests/prompt pins | **[D]** withheld-evidence deviations (pinned digest must be attested, expected prompts must be pinned, expected steps present). Runs with no steps are UNKNOWN. |
| Flood ingestion / starve workers | DoS | **[D]** per-key token bucket with bounded LRU-ish eviction (in-process) or shared DB counters (`RATE_LIMIT_BACKEND=db`), batch size caps, optional async queue with bounded depth (503 + Retry-After), PostgreSQL pool sizing + statement_timeout. |
| Evict all rate-limit buckets | DoS bypass | **[D]** fixed in v0.9: capacity eviction removes only the oldest ~10% of buckets instead of clearing the whole map. |
| Cross-tenant access through new endpoints | key misuse / IDOR | **[D]** tenant-scoped lookups on detections, evidence bundles, investigations, impact, keys; covered by tests. |
| Erase evidence to cover tracks | admin abuse | **[P]** erasure is admin-only, audited, recorded in `erasure_log`; chain verification reports authorised gaps. An admin can still legitimately erase (by design). |
| Silent privilege change through policy edits | insider admin | **[D]** every policy edit creates an audited `policy_revisions` row; simulation endpoint for dry-runs. Four-eyes approval is [F]. |
| Detection evasion by metadata hiding | attacker suppressing telemetry | **[P]** detection findings state `basis=inferred` where telemetry is self-reported; absence of telemetry yields UNKNOWN trust, never TRUSTED. |
| Signing-key theft from host | host compromise | **[P]** key file outside VCS, 0600 best effort, never logged/served; HSM/KMS and Sigstore keyless are [F]. |
| Compromised client host fabricates events | root on agent host | **[P]** server-side expected-state checks + detections; TEE/measured boot [F]. |
| Malicious MCP server / tool | supply-chain | **[D]** digest pinning, MCP attestation check (AT-D003), compromised-integration detection (AT-D009), blast-radius analysis. |
| Prompt injection | retrieved document / tool output | **[P]** prompt-provenance pinning, metadata indicators (AT-D001), unexpected prompt-role detection. Content is hashed by default, so text-level detection requires the app to expose it explicitly. |
| Data exfiltration via tool/MCP calls | compromised or misused integration | **[P]** destination allow-list (`allowed_destinations`) + exfiltration indicator (AT-D007). Metadata is self-reported; egress telemetry integration is [F]. |

## Categories of evidence and how much to trust them

- `basis=observed`: the fact is in recorded telemetry (digest, step order, component state,
  event field). It is as trustworthy as the telemetry source.
- `basis=inferred`: a heuristic interpretation (name/flag/pattern analysis, behavioural
  comparison). Treat as a lead, not proof; tune with feedback and policy threshold.
- Signed evidence proves the record's integrity and issuer, not the truthfulness of a
  compromised producer.

## Out of scope / not claimed

- Detecting attacks that leave no trace in the telemetry AegisTrace receives.
- Independent compliance certification, penetration-test sign-off, or live-provider
  validation (none have been performed; see `docs/compliance/README.md`).
- Protecting against an attacker with full write access to the database *and* the tenant
  chain heads.

## Review cadence

`benchmarks/attackbench/run_attackbench.py` and `run_detection_bench.py` are CI regression
gates. New abuse cases must ship with a fixture and an expected-detection contract. Re-run
`scripts/secret_scan.py`, `bandit`, and the migration gate on every change (CI does).
