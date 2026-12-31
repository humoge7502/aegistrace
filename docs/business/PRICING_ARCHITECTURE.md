# Pricing Architecture (hypothesis — no price validated)

No pricing has been tested with a buyer. This document defines the *metering surface* and
open pricing questions so a real commercial model can be built on measured value rather than
guesses.

## Metering available today (implemented)

`usage_daily` per tenant/day: `events_ingested`, `executions_started`, `outputs_produced`,
`detections_created`, `certificates_issued`; exposed via `GET /api/v1/usage?days=N`.
Plan limits enforced: `retention_days_max`, `api_keys_max`.

## Candidate value metrics

| Metric | Pros | Cons | Observable now? |
|---|---|---|---|
| Events ingested / month | scales with usage, easy to meter | small teams look same as big; penalises verbose instrumentation | ✅ |
| Monitored executions / month | closer to business value | one execution can be one event or ten | ✅ (started count) |
| Retention window (days) | clean tier axis, ties to compliance value | not usage-correlated | ✅ (limit) |
| Number of protected agents / workflows | maps to value | needs counting distinct `agent_ref` | ⚠️ derivable from executions |
| Seats (console users) | standard SaaS | no user accounts yet (API-key only) | ❌ (needs SSO/users first) |

## Draft tier design (aligned with `COMMERCIAL_EDITION.md`)

| | Community | Professional (hypothesis) | Enterprise (hypothesis) |
|---|---|---|---|
| Core verification, detections, certificates, evidence export, offline verify | ✅ free | ✅ | ✅ |
| Retention max | 365 d | 730 d | 3650 d |
| API keys max | 50 | 500 | unlimited |
| Compliance report pack | — | ✅ (template, when built) | ✅ |
| SSO/OIDC | — | — | ✅ (roadmap) |
| Private deployment support | — | — | ✅ |
| Support | community | business hours (proposed) | technical account (proposed) |

Not priced here on purpose: any number would be invented. Candidate approaches to test with
design partners: (a) flat annual per-organisation for Professional with usage band, (b)
per-execution-tier pricing, (c) retention-length licensing. Run willingness-to-pay
conversations before publishing any price.

## Guardrails

- Never paywall offline verification or evidence export — trust in evidence depends on
  anyone being able to verify.
- Never disable existing open-source capability from the Community plan.
- Do not build billing/payment into the product until a price is validated with real buyers
  and the founder approves it (mission rule: no spending/payment processing without approval).
