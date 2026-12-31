# Privacy & Data Protection

AegisTrace is designed around **data minimisation**: collect identity, digests, ordering and
metadata — not payloads.

## 1. What the SDK sends by default

| Data | Default treatment |
|---|---|
| Prompt / system instruction | SHA-256 hash only (`prompt.pinned`) |
| Model request/response content | never sent; only model identity + prompt hash |
| Retrieved documents | `(id, sha256)` references only |
| Tool / MCP arguments | SHA-256 hash (`args_hash`) |
| Output | SHA-256 digest (+ optional `output_id`, `output_kind`) |
| Exceptions | exception type + SHA-256 of message |
| Metadata (step `meta`) | sent as-is but secret patterns redacted; content-named keys hashed server-side |

Raw content leaves the process **only** if the operator sets `capture_content=True` at SDK
init AND allows content on the backend (`AEGISTRACE_ALLOW_CONTENT=true` or tenant
`allow_content`). Even then the backend re-sanitizes: secret-pattern strings are replaced
with `[REDACTED]`, and content keys are hashed unless content is explicitly allowed.

## 2. Server-side redaction (defense in depth)

`backend/app/collect/ingest.py:sanitize_payload` walks every payload recursively:
- keys in `CONTENT_KEYS` (`content`, `text`, `body`, `message`, `messages`, `prompt`,
  `documents`, `document`, `args`, `arguments`, `input`, `output_text`, `value`) have any
  non-hash string value replaced by its SHA-256 hash unless content is allowed;
- secret patterns (`api_key=`, `password:`, `sk-...`, PEM private keys, etc.) are replaced
  with `[REDACTED]` on metadata everywhere;
- already-hashed values (`sha256:...`) pass through unchanged.

## 3. Data subject rights (GDPR / India DPDP mapping)

| Right / requirement | Capability in AegisTrace |
|---|---|
| Access / portability | `GET /api/v1/executions/{id}` + `.../passport` + `.../evidence` (signed bundle) |
| Erasure (Art. 17 / DPDP §12) | `DELETE /api/v1/executions/{id}` with audited erasure-log record (`DATA_RETENTION.md`) |
| Storage limitation | per-tenant `retention_days`, retention run deletes raw events older than cutoff |
| Data minimisation | hash-by-default, content hashed/redacted server-side |
| Integrity & confidentiality | TLS in transit (deploy behind TLS), encryption at rest (deploy on encrypted volumes/DB), hash chains, Ed25519 signatures |
| Accountability | hash-chained audit log of mutations incl. policy/org/key changes |
| Processors / sub-processors | AegisTrace is self-hosted in this repository — no third-party data flows by default |
| Cross-border transfer | deployment-controlled; regional deployment is a matter of where you run the database |
| Breach detection | detections, chain verification, incidents |

## 4. PII handling

- Avoid putting raw PII in `meta`. If you must (e.g. user reference), prefer a hashed
  pseudonymous id (`user_ref` in `execution.started` is stored on the execution and shown in
  blast-radius `affected_users`).
- Content hashing is note *not* anonymisation: low-entropy values can be dictionary-attacked
  from their hash. Do not hash raw secrets or small PII fields into events; omit them.
- `capture_content=True` is a deliberate policy decision: enable per environment, document
  the lawful basis, and apply retention.

## 5. Encryption

- **In transit**: terminate TLS at your ingress/proxy; use TLS for PostgreSQL connections.
- **At rest**: the application does not encrypt database files or key files itself — use
  encrypted volumes (LUKS, EBS encryption, Azure disk encryption) and database TDE if
  required. Private signing keys are written with 0600 permissions (best effort on Windows).
- **Secrets**: never in source control (CI secret scan); provide via environment variables
  or a secret manager.

## 5b. Console users, sessions and SSO (v0.4)

- `users` stores email, display name, role, auth provider, optional OIDC subject id,
  status and last-login timestamp. Passwords are stored only as scrypt hashes with a
  per-user salt; they are never logged or returned. Admin-created/reset passwords are
  shown exactly once.
- `user_sessions` stores SHA-256 hashes of session tokens (never the token), creation /
  expiry / last-seen timestamps, revocation time and the client user-agent string; rows
  are retained for audit until purged.
- `oidc_states` holds short-lived (≤10 min) single-use state + nonce + PKCE verifier rows.
- MFA: `users.totp_secret` stores the TOTP shared secret while enrollment is pending and
  after activation; `users.recovery_codes` stores SHA-256 hashes of single-use recovery
  codes with a `used` flag (plaintext codes are shown once). `failed_login_count`,
  `locked_until` and `totp_last_used_step` support lockout and replay prevention.
- Retention removes console sessions that expired more than 30 days ago and expired OIDC
  state rows; session rows otherwise persist for audit (token hashes only).
- With OIDC configured, sign-in data (email, name, subject) is received from your IdP;
  if JIT provisioning is enabled the first SSO sign-in creates a user in the deployment's
  oldest tenant. Email domains can be restricted (`AEGISTRACE_OIDC_ALLOWED_DOMAINS`).

## 6. AI-assisted investigation

The deterministic investigation report remains the record — template-generated over stored
evidence, no LLM, nothing invented, no cross-tenant retrieval path.

v0.3 adds an **optional** AI summary (`POST /api/v1/investigations/{id}/ai-summary`):
- **Disabled by default** — returns 409 unless an operator sets `AEGISTRACE_AI_SUMMARY_ENDPOINT`
  and `AEGISTRACE_AI_SUMMARY_API_KEY`.
- **Tenant-scoped input** — the caller resolves the tenant and passes only that tenant's
  deterministic report; the AI module never queries the database.
- **Minimised payload** — trimmed evidence view (timeline ≤ 80 events, outputs/certificates/
  dependent components ≤ 20 each), no raw content beyond what the report already holds
  (content is hashed unless the tenant opted in).
- **Labelled output** — stored as `ai_generated: true` with model id, evidence refs and a
  disclaimer that it is interpretation, not evidence; the call is audited.
- **Data leaving the boundary** — calls the operator-configured OpenAI-compatible provider;
  if you cannot send investigation data to a model provider, leave it unconfigured.

## 7. What is NOT claimed

- No GDPR/DPDP/SOC 2/ISO certification or legal review has been completed. The above maps
  capabilities to obligations as readiness material, not legal advice or compliance status.
  See `docs/compliance/README.md`.
