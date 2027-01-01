# AttackBench & DetectionBench — Scenario Catalogue (v0.2)

Two suites, both harmless local simulations. Run via `make bench` or the scripts in
`benchmarks/attackbench/`. Results are committed in `docs/benchmarks/`.

## AttackBench — deviation engine (14 attacks + 3 benign)

Definition of detected: finished execution not `TRUSTED` (or, for post-hoc compromise,
outputs invalidated + certificates revoked).

| # | Scenario | What the fixture simulates | Expected signal |
|---|---|---|---|
| 1 | model-tampering | model artifact digest ≠ pinned digest | `digest_mismatch` (critical) → UNTRUSTED |
| 2 | prompt-tampering | pinned system prompt hash ≠ baseline hash | `prompt_mismatch` (critical) → UNTRUSTED |
| 3 | dataset-poisoning | retrieval corpus digest ≠ pinned | `digest_mismatch` |
| 4 | dependency-substitution | package digest ≠ pinned | `digest_mismatch` |
| 5 | container-modification | runtime/container digest ≠ pinned | `digest_mismatch` |
| 6 | rag-poisoning | unexpected retrieval index added | `unexpected_component` + path deviation |
| 7 | tool-compromise | tool digest ≠ pinned | `digest_mismatch` |
| 8 | mcp-compromise | MCP server digest ≠ pinned | `digest_mismatch` |
| 9 | runtime-manipulation | unexpected runtime step | `unexpected_component` |
| 10 | path-deviation | extra MCP step inserted; output identical | `path_deviation` + `unexpected_component` |
| 11 | multi-component | two components tampered together | both digest mismatches |
| 12 | forged-attestation | attacker swaps certificate subject digest | signature verification fails |
| 13 | stale-trust | no steps recorded (collector silent) | missing provenance → UNKNOWN |
| 14 | historical-dependency-compromise | component compromised after clean run | propagation: outputs invalidated, cert revoked |
| B1 | benign-exact | clean expected run | TRUSTED + certificate |
| B2 | benign-meta-variation | clean run with differing metadata | TRUSTED |
| B3 | benign-recovery-flow | compromise → recover → rerun_of | RE-CERTIFIED |

Committed metrics: precision 1.0, recall 1.0, accuracy 1.0 (see caveats in
`BENCHMARK_METHODOLOGY.md`).

## DetectionBench — runtime detection rules (12 attacks + 4 benign)

Definition of detected: expected rule id fires on the target execution. Benign = no rule
fires on any execution in the scenario.

| Scenario | Fixture | Expected rule |
|---|---|---|
| compromised-integration | use a component marked COMPROMISED | `AT-D009` (critical, observed) |
| prompt-injection-metadata | step metadata contains "ignore previous instructions" | `AT-D001` (high, inferred) |
| dependency-substitution | package digest changes between runs of same agent | `AT-D004` (critical, observed) |
| model-routing-change | model target differs from prior run | `AT-D005` (high, inferred) |
| tool-misuse | destructive tool name (`tool:delete_records`) | `AT-D002` (high, inferred) |
| privilege-boundary | privileged tool name (`tool:grant_admin`) | `AT-D008` (+ D002) |
| exfiltration-indicator | outbound tool with `external_destination` metadata | `AT-D007` (critical/high, inferred) |
| mcp-unattested | MCP step missing digest while baseline pins it | `AT-D003` (high) |
| replay-duplicate | 3 identical execution fingerprints | `AT-D010` (medium, observed) |
| policy-bypass | step metadata `policy_override: true` | `AT-D012` (high, observed) |
| behaviour-loop | same step repeated 3× | `AT-D011` (low/medium) |
| prompt-provenance-change | system prompt hash differs from previous run | `AT-D001` |
| benign-clean | exact expected run | none |
| benign-unregistered-first-run | first run of a new agent | none |
| benign-safe-tool | ordinary `tool:send_email` call | none |
| benign-repeated-deterministic | same deterministic run twice | none (D010 requires 3) |

Committed metrics: 14/14 attacks, 4/4 benign, P=R=Accuracy=1.0; detection processing
median ~27 ms. See `docs/benchmarks/detection-bench-results.json`.

## Rule catalogue (v1.0.0)

| Rule | Category | Default severity | Confidence | Basis |
|---|---|---|---|---|
| AT-D001 | prompt_injection | high | 0.55–0.6 | inferred |
| AT-D002 | tool_abuse | high | 0.55 | inferred |
| AT-D003 | mcp | high | 0.6–0.75 | inferred |
| AT-D004 | supply_chain | critical | 0.8 | observed |
| AT-D005 | model_integrity | high | 0.6–0.85 | inferred |
| AT-D006 | data_access | medium | 0.45–0.8 | inferred |
| AT-D007 | exfiltration | critical/high | 0.45–0.6 | inferred |
| AT-D008 | privilege | critical | 0.6 | inferred |
| AT-D009 | integration_integrity | critical | 0.95 | observed |
| AT-D010 | replay | medium | 0.5 | observed |
| AT-D011 | behaviour | medium/low | 0.4–0.6 | inferred |
| AT-D012 | policy | high | 0.65 | observed |

Rules are alert-only unless tenant policy sets `enforce_detections=true` (threshold
`detection_min_confidence`). Feedback (`false_positive` etc.) is stored for tuning.

## What is NOT covered here

- Cross-tenant isolation, malformed events, evidence tampering, key revocation and
  retention/erasure are covered by **pytest suites** (`test_security.py`,
  `test_evidence.py`, `test_enterprise.py`, `test_ingest_v2.py`), not by these bench files.
- No real-provider or live-network attack simulation is performed.
