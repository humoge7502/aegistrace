# ROI Measurement Framework

Purpose: measure whether AegisTrace creates value in a real deployment **without inventing
numbers**. Fill every field with measured data; mark missing data as "not measured".

## Value categories

| Category | What improves | How to measure | Baseline (before) | After | Evidence |
|---|---|---|---|---|---|
| Incident triage time | Time to answer "what influenced this output and what else was affected?" | Minutes from alert to a written affected-output list (timed tabletop or real incident) | | | Investigation report timestamps |
| Affected-scope accuracy | Outputs/users identified vs actual scope | Compare blast-radius list against manual audit findings | | | `GET /impact/components/{id}` export |
| Audit/evidence effort | Time to produce auditor-acceptable evidence | Hours to assemble + independent verification success (0/1) | | | Verified evidence bundle |
| False-positive burden | Alert noise | False-positive detections per 100 executions (from feedback loop) | | | `/api/v1/detections?status=false_positive` + `/usage` |
| Coverage | Fraction of important workflows monitored | # executions with baseline & verdict / total pilot executions | | | `/api/v1/executions` filter |
| Engineer onboarding cost | Time to instrument | Hours from starting SDK integration to first TRUSTED execution | | | onboarding log |

## Method

1. Pick 2–3 metrics *before* starting the pilot; write the definition and data source.
2. Record the manual baseline process (e.g. "how do you answer 'what was affected?' today,
   and how long does it take?").
3. Run the pilot (see `PILOT_GUIDE.md`); collect evidence from AegisTrace APIs, not
   anecdotes.
4. For time savings, measure with the same scenario pre/post where possible; otherwise label
   estimates as estimates.
5. Translate to money only with the customer's own loaded-hour rate — never assume it for
   them. Show the formula, not just the result.

## Example calculation template (illustrative, NOT a claim)

> If triage drops from A to B hours per incident and the organisation has I incidents per
> quarter at a loaded cost of C per hour: quarterly saving = I × (A − B) × C. Plug in the
> customer's measured A, B, I and C. Do not cite this template as a result.

## Anti-patterns (do not do)

- Reporting detection precision without stating fixture provenance and sample size.
- Comparing to competitors on made-up numbers; use capability-level comparison only.
- Multiplying "hours saved" by incidents that never happened.
- Citing benchmark throughput as capacity without a load test on the customer's hardware.

## Artifacts to collect at pilot end

- Metrics table above with evidence links (bundle serials, investigation ids, usage exports).
- Detection precision/recall estimate on the pilot's real reviewed sample (counts + review
  method, not a bare percentage).
- Signed customer statement (optional, only with written consent).
