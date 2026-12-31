# Incident Response

Two audiences: (A) using AegisTrace during a security incident in *your* AI system;
(B) responding to an incident in AegisTrace itself.

## A. Using AegisTrace during an AI incident

### 1. Detect & triage
- Security Centre (`/app/security`) lists detections with severity, confidence and `basis`.
  `basis=observed` findings are recorded facts; `basis=inferred` are heuristic leads.
- If tenant policy has `enforce_detections=true`, qualifying detections already drive trust
  states (UNTRUSTED/DEGRADED) and quarantine outputs; otherwise treat them as alerts.
- Check open incidents (`/app/incidents`) and integrity events. Query the API:
  `GET /api/v1/detections?severity=critical`, `GET /api/v1/integrity-events`.

### 2. Contain
- Flag the component: `POST /api/v1/components/{id}/trust`
  `{"state":"COMPROMISED","reason":"<why>"}`. This marks every dependent execution
  UNTRUSTED, quarantines outputs, revokes active certificates and opens an incident with
  hop-by-hop evidence. Use `compromised_since` (ISO-8601) with tenant policy
  `compromised_propagation=from_compromise_time` to scope impact to a window.
- Optional: rotate API keys (`POST /api/v1/auth/keys/{id}/rotate`) and the signing key
  (`POST /api/v1/keys/rotate` then revoke the old one) if you suspect key compromise.

### 3. Assess blast radius
- `GET /api/v1/impact/components/{id}`: `confirmed` (direct observed use while compromised or
  digest mismatch) vs `possible` (declared dependency hops, lower confidence), exposure
  window, dependent components, affected outputs (quarantined), certificates, affected users
  (from execution metadata), remediation recommendations.
- The report is explicit about uncertainty — do not present "possible" as confirmed.
- For a suspicious output: `GET /api/v1/executions/{id}/lineage` walks backwards to the
  contributing components (or use `/api/v1/graph/traverse?...&direction=backward`).

### 4. Investigate & preserve evidence
- Open a case: `POST /api/v1/investigations {"title":..., "root_component_id":...}`; add
  notes; `POST /api/v1/investigations/{id}/report` builds a deterministic report from stored
  evidence (timeline, detections, blast radius, remediation, limitations).
- Export evidence for each affected execution: `GET /api/v1/executions/{id}/evidence`.
  Verify offline: `aegistrace-verify bundle bundle.json --public-key operator.pem`.
- Do **not** run erasure/retention on affected records during the investigation.

### 5. Remediate & recover
- Restore the verified component/tool/model version, then recover:
  `POST /api/v1/components/{id}/trust {"state":"TRUSTED","reason":"...","new_digest":"sha256:..."}`.
  Historical outputs stay untrusted — recovery enables re-execution, not silent re-trusting.
- Re-run affected workloads with `rerun_of=<affected external id>`; a clean re-run becomes
  `RE-CERTIFIED` with a fresh certificate.
- Resolve incidents (`POST /api/v1/incidents/{id}/actions {"action":"resolve"}`) and the
  investigation (`PATCH /api/v1/investigations/{id} {"status":"resolved"}`).

### 6. Close out
- Document root cause, timeline, affected users/outputs, evidence bundle refs, and whether
  the incident triggered any regulatory notification obligation (AegisTrace does not decide
  that for you).
- Record false-positive feedback on detections that were noise (`POST /detections/{id}/feedback`)
  so tuning has a dataset.

## B. AegisTrace platform incident

1. Preserve logs and `/metrics`; take a database snapshot before remediation.
2. Verify hash chains: `GET /api/v1/evidence/chain/verify`. If a chain is broken, treat the
   affected tenant's records as untrusted and follow `OPERATIONS.md §5`.
3. If a signing key is suspected compromised: rotate first, then revoke the old key; publish
   the new public key; affected certificates now verify as invalid by design.
4. Revoke compromised API keys (audit rows show actor/action). Rotate `AEGISTRACE_BOOTSTRAP_KEY`
   if the bootstrap key leaked (create new admin key, revoke old).
5. Restore from backup only after identifying the cause; re-verify chains and re-issue
   certificates if needed (certificates are stored in the DB; bundles exported earlier keep
   independent validity unless the signing key was revoked).

## Contacts

Security reports: private advisory on the repository (see `SECURITY.md`). No on-call rotation
exists for this repository; adjust SLAs for your deployment.
