# Pilot Deployment Guide (Design-Partner Pilot)

A 4–6 week, no-fee, written-scope pilot to validate AegisTrace on one real AI workflow.
**No pilots have been run yet — this is the plan.**

## 1. Entry criteria

- One agent/RAG/tool workflow in staging or production with a named technical owner.
- A person who can define the expected contract (model, tools, prompts, retrieval sources).
- Security/compliance sponsor who will read an evidence bundle.
- Deployment target: one VM/container host + PostgreSQL (or accept SQLite for evaluation).

## 2. Pilot scope (keep it narrow)

| In scope | Out of scope (pilot 1) |
|---|---|
| 1 agent workflow, 1 environment | org-wide rollout |
| 1–3 roles of API keys | SSO (not implemented) |
| Baseline for that agent | auto-derived baselines |
| Detections in alert-only mode, then optionally enforced | tuning detections across many agents |
| 1 tabletop incident exercise (simulated deviation) | real red-team of the customer's AI |

## 3. Week-by-week

**Week 0 — setup.** Sign one-page pilot agreement (data handling, no fees, success criteria,
contacts). Deploy via `DEPLOYMENT.md`; rotate bootstrap key; create agent/operator/viewer
keys; confirm `/readyz`, chain verification valid.

**Week 1 — instrumentation.** Add `aegistrace.init` + `@trace` to the pilot workflow, plus
the 1–2 relevant integrations. Decide content policy (default: hashed). Verify executions
appear (`/app/executions`).

**Week 2 — baselines.** Encode the expected contract in a baseline JSON (see
`examples/enterprise_app.py`); register via `POST /api/v1/baselines`; run 5–10 executions
and confirm TRUSTED + certificate on clean runs, and that a deliberate metadata deviation
(test environment) produces UNTRUSTED with an explanation.

**Week 3 — detections & response.** Review detections (precision on real traffic; record
false positives via feedback). Run a tabletop: compromise a component in staging, walk the
blast radius, generate an investigation report, export + verify a bundle offline with
`aegistrace-verify`.

**Week 4–5 — evidence & audit.** Have the security sponsor verify a bundle independently
(no console access). Test retention dry-run and erasure on synthetic data. Collect
feedback/feature requests.

**Week 6 — readout.** Joint review against success criteria; decide continue / adjust / stop.

## 4. Success criteria (agree before starting; examples)

- ≥ 90% of pilot workflow executions carry a verified provenance pass (TRUSTED or explained
  UNKNOWN/UNTRUSTED with a cause).
- A simulated deviation is detected and the affected output identified within 15 minutes
  using the console.
- An independent reviewer verifies an exported evidence bundle offline without help.
- False-positive detections per 100 executions are understood and documented.
- Stakeholders can state the difference between `observed` and `inferred` findings.

## 5. Data handling

- Default: no raw prompts/outputs stored (hash only). If content is required, written
  approval + retention setting + (recommended) encrypted volumes.
- Pilot data stays in the customer's environment; issuer does not need remote access.
- At pilot end: customer may export evidence bundles; erasure/retention per agreement.

## 6. Risks / known gaps to disclose up front

- No SSO/per-user accounts; API keys only.
- Integrations tested against stubs, not live providers.
- Docker compose not yet run end-to-end in the issuer's environment (verify on your host
  early; manual install is the fallback).
- No external audit/pen-test/certification yet.
- SQLite single-node is not an HA design; use PostgreSQL for anything shared.
