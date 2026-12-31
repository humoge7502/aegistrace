# Commercial Proposal Template (Draft)

> Template only — not a contract, not legal advice. Any actual engagement requires founder
> review and legal drafting. Do not send without approval.

**To:** [Customer organisation], [Contact name/role]
**From:** [AegisTrace maintainer], [date]
**Subject:** Pilot proposal — verifiable execution integrity for [AI workflow]

## 1. Situation (what we understand)

[Customer] operates [AI workflow] where [outputs/decisions] depend on [model(s), retrieval
sources, tools/MCP servers]. Their security/compliance team needs evidence that executions
follow approved paths and that a compromised component's impact can be determined and proven.

## 2. Proposed pilot (weeks 1–6)

Scope: one workflow, one environment. See `PILOT_GUIDE.md`.
Deliverables:
- Deployment of AegisTrace (self-hosted) with [PostgreSQL] + console.
- Instrumentation of [workflow] via the Python SDK + [integration].
- Expected-execution baseline(s) for [agent(s)].
- Detection review session + false-positive feedback log.
- Tabletop incident exercise: simulated component compromise → blast radius → investigation
  report → offline evidence verification.
- Written readout against the agreed success criteria.

## 3. What the customer provides

- Technical owner + security reviewer; staging access; [N] agent-hours over 6 weeks.
- Baseline inputs (model list, allowed tools, prompt hashes/digests).
- Test environment for the simulated deviation (never production).

## 4. Commercial terms (pilot)

- Fee: **none** for the pilot (or [proposed]).
- Data: default no raw prompts/outputs stored; retention [X] days; customer owns all data
  and evidence bundles; erasure on request.
- No customer logos, quotes, case studies or public references without written consent.

## 5. Post-pilot options (to be priced after validation)

- Community (self-host, MIT) — no cost.
- Professional / Enterprise: see `COMMERCIAL_EDITION.md`; pricing [to be defined].
- Support: [to be defined].

## 6. Explicit limitations to be acknowledged by both sides

- Integrations are stub-verified; live-provider paths will be validated in the pilot.
- No independent security audit/pen-test or compliance certification exists yet.
- SSO/OIDC not implemented; access is via API keys.
- Compromise of the client host can fabricate telemetry (server-side checks raise the bar).
- Benchmarks are fixture-bound and co-authored; not evidence of production detection rates.

## 7. Decision requested

Approve the 6-week pilot scope and nominate [technical owner] + [security reviewer] by [date].

---
_Version: draft template, v0.2, not approved for external distribution._
