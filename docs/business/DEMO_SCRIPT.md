# Product Demonstration Script (15–20 minutes)

A live walkthrough using the real server + real SDK. Everything is local & harmless:
the "model", "MCP server" and "tool" are deterministic fixtures. No real customer data.

## 0. Setup (before the meeting)

```bash
source .venv/Scripts/activate
python demo/killer_demo.py            # self-contained: starts API on :8420, runs 5 phases
# For a persistent console demo instead:
python -c "import uvicorn; from backend.app.main import app; uvicorn.run(app, port=8420)"
cd frontend && npm start              # :3000
```
If using the console: sign in with the bootstrap key; keep the terminal with the demo
output visible for exact numbers/serials.

## 1. The question (1 min)

"For this AI support agent, can you tell me which model, prompts, documents, MCP server and
tools influenced this answer — and prove the record wasn't altered?"

## 2. Clean execution → expected vs observed (3 min)

Run the demo phase 1 (or show an existing TRUSTED execution):
- point at the passport: 4 steps, baseline id, pinned digests, prompt hash; verdict
  **TRUSTED**; certificate serial; open Certificates → **verify** → VALID.
- key message: this isn't a log; it's a contract check. The baseline pinned what was allowed.

## 3. The interesting attack: tampered MCP, normal-looking output (4 min)

Run demo phase 3 (path deviation) / phase 2 (digest mismatch):
- output text is identical to a normal answer ("refund approved") — the output alone gives
  nothing away.
- verdict **UNTRUSTED**; integrity events list digest mismatch / unexpected component with
  expected vs observed.
- open the execution graph: the unexpected MCP node is flagged; evidence JSON is shown.

## 4. Compromise propagation & blast radius (4 min)

Show the incident from phase 4 (or click Components → compromise a component):
- affected executions → outputs quarantined → certificate REVOKED → incident with hop chains.
- open `GET /impact/components/{id}` (or the investigation report) — **confirmed vs possible**
  exposure, exposure window, affected outputs, remediation. Emphasise uncertainty is explicit:
  declared dependency hops are "possible", not proven.
- Security Centre: show a detection (e.g. AT-D009 compromised integration in use) and read
  `confidence` + `basis` aloud.

## 5. Expected & verified evidence offline (3 min)

- `GET /api/v1/executions/{id}/evidence` → save bundle.
- In a terminal: `aegistrace-verify bundle bundle.json` → `valid: true`, with checks listed
  (bundle hash, attestation signature, event hashes, certificate).
- Tamper the bundle in an editor (change trust_state) → verify again → `valid: false`.
- Key point: verification needs no dashboard and no AegisTrace server.

## 6. Recovery & re-certification (2 min)

- Recovery restores the component; **historical outputs stay untrusted**.
- Re-run with `rerun_of` → **RE-CERTIFIED** with a fresh certificate signed by the active key.
- Mention key rotation: old certificate still verifies (retired); revoking the old key
  invalidates it — demonstrated in the Evidence Centre.

## 7. Honest close (2 min)

Show the limitations slide (from `docs/FINAL-REPORT.md` / `docs/reports/V0.2-REPORT.md`):
client-host compromise, stub-verified integrations (live untested), fixture co-authorship in
benchmarks, no independent audit yet, no SSO. Invite the security reviewer to run the
offline verifier themselves.

## Common demo failure modes

- Port 8420 busy → stop the other server first.
- Console shows "Backend unreachable" → `AEGISTRACE_API_URL` wrong for `next start`.
- Certificate verify fails because an earlier demo rotated/revoked keys → start from a fresh DB.
- Demo external mode requires `AEGISTRACE_BOOTSTRAP_KEY` matching the running server.
