# Commercial Editions & Entitlements

Billing-ready edition architecture implemented in `backend/app/core/entitlements.py` and
surfaced via `GET /api/v1/entitlements` and `GET /api/v1/org`. **No payment processing or
subscription billing is wired.** `Tenant.plan` is set at bootstrap (`AEGISTRACE_DEFAULT_PLAN`,
default `community`) or by a future billing integration; there is no self-service plan
change endpoint.

Design rule: the Community edition keeps every core capability present in this repository.
Paid tiers raise limits and reserve enterprise administration features. Nothing is
artificially crippled.

## Plans

| | Community | Professional | Enterprise |
|---|---|---|---|
| Price | Free (MIT self-host) | Not set (hypothesis) | Not set (hypothesis) |
| Provenance, graph, baselines | ✅ | ✅ | ✅ |
| Expected-vs-observed verification | ✅ | ✅ | ✅ |
| Runtime detection engine (12 rules) | ✅ | ✅ | ✅ |
| Certificates + evidence bundles + offline verify | ✅ | ✅ | ✅ |
| Signing-key rotation/revocation | ✅ | ✅ | ✅ |
| Hash-chain verification | ✅ | ✅ | ✅ |
| Investigation workspace | ✅ | ✅ | ✅ |
| API keys max | 50 | 500 | unlimited |
| Raw-event retention max | 365 days | 730 days | 3650 days |
| Compliance reporting (`GET /reports/compliance` JSON+markdown, gated 402 on community) | ❌ | ✅ | ✅ |
| OIDC SSO (`sso` feature: SSO callback gated 402 on lower plans; local users/sessions available on all plans) | ❌ | ❌ | ✅ |
| Two-person approvals | ✅ (opt-in setting) | ✅ | ✅ |
| SSO / OIDC | ❌ | ❌ | ✅ (flag only; not implemented) |
| Private deployment option | ❌ | ❌ | ✅ (flag only) |

Limits are enforced where implemented:
- `PUT /api/v1/org` returns **402** when `retention_days` exceeds the plan's
  `retention_days_max`.
- `POST /api/v1/auth/keys` and key rotation return **402** when the key count exceeds
  `api_keys_max`.
- `GET /api/v1/reports/compliance` returns **402** on the Community plan; the
  `compliance_reports` feature flag is now the first gating feature (admin switches plans
  via `POST /api/v1/admin/plan`, audited, no payment processing).

Feature flags: `compliance_reports` (Professional+) and `sso` (Enterprise, OIDC SSO gated
in the callback) now gate real features; `private_deployment` remains a placeholder for
roadmap work — do not sell it as available.

## What is NOT part of the commercial layer

- No usage-based charging, invoicing, tax, trials, or plan upgrade/downgrade flows.
- No license enforcement/DRM; the code is MIT-licensed and fully functional without any
  plan state.
- No fabricated prices or customer commitments; pricing hypotheses live in
  `docs/business/PRICING_ARCHITECTURE.md`.

## Metering (billing-ready)

`usage_daily` records per-tenant per-UTC-day counters: `events_ingested`,
`executions_started`, `outputs_produced`, `detections_created`, `certificates_issued`.
`GET /api/v1/usage?days=N` returns daily rows + totals + plan. This is the data a future
billing system would meter on (e.g. events/month, retention window, seats).

## Edition boundary rationale

- Retention and key counts are natural, measurable value axes that do not degrade security
  for community users.
- Evidence export, offline verification and detections stay free: trust in the evidence
  layer depends on anyone being able to verify it.
- Enterprise value is administration (SSO, approvals, compliance reports, private
  deployment, support), which is where enterprise buyers actually need controls.
