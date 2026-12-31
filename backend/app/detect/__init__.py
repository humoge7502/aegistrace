"""Runtime trust & threat detection engine.

Rules operate ONLY on telemetry AegisTrace actually receives (step metadata,
digests, prompt-pin events, baseline contracts, prior executions). Every finding
carries:
  - `rule_id` / `rule_version` (detection versioning)
  - `severity`
  - `confidence` (explicit heuristic strength, not a probability claim)
  - `basis`: `observed` (fact present in recorded telemetry) or `inferred`
  - `evidence` (the exact fields that triggered it)

No rule claims to detect an attack it cannot see. Limitations are documented in
docs/security/threat-model.md and docs/ATTACKBENCH.md.
"""
