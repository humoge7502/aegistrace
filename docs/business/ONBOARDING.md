# Customer Onboarding Guide (Self-Service)

For a new team taking AegisTrace from zero to first verified execution in ~30 minutes.

## 1. Install & start (local)

```bash
git clone <repo> aegistrace && cd aegistrace
python -m venv .venv && source .venv/Scripts/activate
pip install -e ./backend -e ./sdk
uvicorn backend.app.main:app --port 8420
```
Watch the startup log for the one-time bootstrap admin key (or set
`AEGISTRACE_BOOTSTRAP_KEY` yourself). Keep it in your password manager.

Optional console:
```bash
cd frontend && npm ci && AEGISTRACE_API_URL=http://127.0.0.1:8420 npm run build && npm start
# http://localhost:3000/login → paste the admin key
```

## 2. Create role keys

In Administration (or API): create an `agent` key for your application, an `operator`
key for responders, a `viewer` key for auditors. Then sign out of the bootstrap key and
revoke it (`POST /api/v1/auth/keys/{id}/revoke`) — make sure another admin key exists first.

## 3. Instrument your app (3 lines)

```python
import aegistrace
aegistrace.init(endpoint="http://127.0.0.1:8420", api_key="at_<agent>",
                agent_ref="my-agent", agent_version="1.0.0", environment="staging")

@aegistrace.trace
def my_agent(question: str):
    ...
```
Add one integration for your provider (`INTEGRATIONS.md`) or use `aegistrace.step(...)`
around retrieval/tool/MCP calls. Run it — you should see the execution under
Executions (it will be `UNKNOWN` until a baseline exists: **UNKNOWN ≠ TRUSTED**).

## 4. Register the expected contract (baseline)

```json
POST /api/v1/baselines
{
  "agent_ref": "my-agent", "agent_version": "1.0.0", "environment": "staging",
  "mode": "sequence",
  "steps": [
    {"seq": 1, "kind": "model", "target": "openai/gpt-4o-mini"},
    {"seq": 2, "kind": "retrieval", "target": "kb://policies"},
    {"seq": 3, "kind": "tool", "target": "tool:send_email"}
  ],
  "allowed": {"model": ["openai/gpt-4o-mini"], "retrieval": ["kb://policies"], "tools": ["tool:send_email"]},
  "component_digests": {"tool:send_email": "sha256:<your tool/build digest>"},
  "prompt_hashes": {"system": "<sha256 of system prompt via aegistrace.redaction.hash_content>"}
}
```
Notes: target strings must match what the SDK records; digests you don't pin are not
verified — pin what matters; prompt hashes are computed with `hash_content` (canonical).

Run again → should be `TRUSTED` with a certificate. Change something the contract pins →
`UNTRUSTED` with an integrity event explaining what differed.

## 5. Read your first Security Centre

- Detections show severity, confidence and `basis`. `observed` = recorded fact; `inferred`
  = heuristic lead. Mark noise as false positive (feedback is stored).
- Detections do not change trust states unless you enable it in Policy Centre
  (`enforce_detections`, `detection_min_confidence`) — start alert-only.

## 6. Export and verify evidence

1. Open an execution → copy its id → `GET /api/v1/executions/{id}/evidence` (or use the
   console link) → save `bundle.json`.
2. `pip install "aegistrace[verify]"`
3. `aegistrace-verify bundle bundle.json --public-key operator.pem` (get the PEM from
   `/api/v1/keys/public`; store it out-of-band for stronger trust).
4. Exit code 0 = signature + bundle hash + event hashes + certificate checks pass.

## 7. Next steps

- `INCIDENT_RESPONSE.md` for the compromised-component runbook.
- `docs/business/PILOT_GUIDE.md` for a structured evaluation.
- Common pitfalls: unknown agent_ref (no baseline → UNKNOWN); target/kinds mismatch between
  baseline and SDK; `environment` set in SDK but baseline has none (no match unless a
  default-environment baseline exists); raw content expectations without the double opt-in.
