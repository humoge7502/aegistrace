# Customer Onboarding Pack — AegisTrace v0.9.2

A practical checklist for a design-partner pilot or self-service evaluation, from zero to a
first verified execution with offline-verifiable evidence. **No customer pilots, testimonials,
revenue or production deployments exist yet** — treat all customer-facing claims as unvalidated
hypotheses and disclose the known gaps in §8 up front.

## 1. Pilot checklist (what "ready" looks like)

- [ ] Pilot scope agreed: 1 agent/RAG/tool workflow, 1 environment, named technical owner,
      security/compliance sponsor who will review an evidence bundle.
- [ ] Deployment target chosen: Docker Compose (PostgreSQL 16) or manual venv + SQLite for
      evaluation.
- [ ] Data-handling decision recorded: default is **hash-only** (no raw prompts/outputs). If
      content capture is needed, written approval + retention setting + encrypted volumes.
- [ ] Secrets provisioned outside VCS: `POSTGRES_PASSWORD`, `AEGISTRACE_BOOTSTRAP_KEY`, signing
      key directory permissions, TLS termination at ingress.
- [ ] Bootstrap admin key rotated; `agent`, `operator`, `viewer` role keys created.
- [ ] Pilot workflow instrumented (Python or TypeScript SDK) and executions visible.
- [ ] Baseline registered; clean run yields `TRUSTED` + certificate; deliberate deviation in a
      test environment yields `UNTRUSTED` with an explanation.
- [ ] Detections reviewed; false positives marked through feedback.
- [ ] Tabletop compromise exercise completed: propagate, blast radius, investigation report,
      export bundle, offline verify with `aegistrace-verify`.
- [ ] Retention dry-run and erasure tested on synthetic data; chain verification valid.
- [ ] Feedback channels agreed; readout scheduled.

## 2. Docker Compose quickstart (PostgreSQL 16 + async worker + console)

```bash
# from the repository root
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export AEGISTRACE_BOOTSTRAP_KEY="at_$(openssl rand -hex 24)"   # store in your vault
cd deploy
docker compose up -d --build

# wait for all four services to report healthy
docker compose ps
curl -fsS http://127.0.0.1:8420/readyz
# -> {"status":"ready","version":"0.9.2","key_id":"aegistrace-dev-1","database":"ok"}

# console: http://localhost:3000/login
```

Compose services: `postgres` (`postgres:16-alpine`), `backend` (FastAPI on 8420, async ingest,
DB rate limiter, JSON logs, `/readyz` healthcheck), `worker` (`python -m
backend.app.collect.worker`), `frontend` (Next.js standalone on 3000). Volumes: `pgdata`,
`keys` (shared signing-key directory).

Manual alternative (SQLite, single host):

```bash
python -m venv .venv && source .venv/Scripts/activate
pip install -e "./backend[postgres]" -e "./sdk"
uvicorn backend.app.main:app --port 8420
# bootstrap admin key printed once to stderr unless AEGISTRACE_BOOTSTRAP_KEY is set
cd frontend && npm ci && AEGISTRACE_API_URL=http://127.0.0.1:8420 npm run build && npm start
```

## 3. First-hour security setup

1. Sign in to the console (or call the API) with the bootstrap admin key.
2. Create role-scoped API keys (`POST /api/v1/auth/keys` or Administration → API keys):
   - `agent` for the instrumented application (ingest-only),
   - `operator` for responders (mutations, feedback, investigations),
   - `viewer` for auditors (read-only).
3. Rotate the bootstrap key and revoke the old key
   (`POST /api/v1/auth/keys/{id}/rotate`, then revoke the old id — last active admin key is
   protected with 422).
4. Create console users (`POST /api/v1/users`), enable TOTP MFA from Administration → My
   security, and consider `PUT /api/v1/org {"require_approvals": true}`.
5. Decide `allow_content` (default `false`) and `retention_days` (Community 365 /
   Professional 730 / Enterprise 3650 max).
6. Record the signing public key out-of-band (`GET /api/v1/keys/public`); store it where the
   auditor can access it independently. Back up the `keys` volume separately from the DB.
7. Verify baseline state: `GET /readyz`, `GET /api/v1/evidence/chain/verify` → `valid: true`.

## 4. Instrument the application (Python SDK)

```python
import aegistrace

aegistrace.init(
    endpoint="http://127.0.0.1:8420",
    api_key="at_<agent-key>",
    agent_ref="my-agent",
    agent_version="1.0.0",
    environment="staging",
    project="pilot",
)

@aegistrace.trace
def my_agent(question: str):
    aegistrace.pin_prompt("system", SYSTEM_PROMPT)   # hash only by default
    with aegistrace.step("retrieval", "kb://policies") as s:
        docs = retrieve(question)
        s.record_documents(docs)
    with aegistrace.step("model", "openai/gpt-4o-mini"):
        answer = call_model(question, docs)
    return answer
```

- Add a provider integration for automatic step capture (`INTEGRATIONS.md`: OpenAI, Anthropic,
  Gemini, Azure OpenAI, Bedrock, Hugging Face, LiteLLM, LangChain, LlamaIndex, MCP, RAG, tools
  — all stub-verified, not live-tested here; validate the one you use against your provider).
- For sub-agents use `aegistrace.child_run(...)`; declare component dependencies with
  `declare_dependency(...)` for blast-radius traversal.
- TypeScript/Node: zero-dependency ESM SDK in `sdk-ts/` (`withRun`, `step`, `childRun`) emits
  the same schema-v2 vocabulary with canonical digest parity.
- Run one execution; it should appear under `/app/executions` with trust state `UNKNOWN`
  (**UNKNOWN ≠ TRUSTED** until a baseline exists).

## 5. Register the baseline (expected contract)

```http
POST /api/v1/baselines
{
  "agent_ref": "my-agent",
  "agent_version": "1.0.0",
  "environment": "staging",
  "mode": "sequence",
  "steps": [
    {"seq": 1, "kind": "retrieval", "target": "kb://policies"},
    {"seq": 2, "kind": "model", "target": "openai/gpt-4o-mini"}
  ],
  "allowed": {
    "retrieval": ["kb://policies"],
    "models": ["openai/gpt-4o-mini"]
  },
  "component_digests": {"openai/gpt-4o-mini": "sha256:<pinned-digest>"},
  "prompt_hashes": {"system": "<sha256 via aegistrace.redaction.hash_content>"},
  "allowed_destinations": [],
  "document_hashes": []
}
```

Notes: target strings must match what the SDK records; pin only what matters (unpinned values
are not verified); withheld evidence (missing pinned digest/prompt/step) is itself a deviation;
`environment` must match between SDK and baseline. Re-run → `TRUSTED` + certificate; change a
pinned value in a test environment → `UNTRUSTED` + integrity event explaining what differed.
Digest pinning is trust-on-first-use unless governed by your change process.

## 6. Verify evidence offline (`aegistrace-verify`)

```bash
# 1. Export a signed, self-contained bundle (console button on /app/executions/[id], or API)
curl -fsS -H "X-API-Key: $VIEWER_KEY" \
  "$API/api/v1/executions/<id>/evidence" > bundle.json

# 2. Save the operator public key out-of-band
curl -fsS "$API/api/v1/keys/public"   # pick the active key's public_key_pem

# 3. Install verifier and verify offline (no backend/database required)
pip install "aegistrace[verify]"
aegistrace-verify bundle bundle.json --public-key operator.pem
# exit 0 = bundle hash, attestation signature + DSSE, event hashes, certificate checks pass
# exit 1 = tampered or invalid

# Certificate and DSSE (checkpoint / release manifest) verification
aegistrace-verify certificate cert.json --public-key operator.pem --fingerprint sha256:...
aegistrace-verify dsse checkpoint.json --public-key operator.pem
```

External anchoring: schedule `python scripts/anchor_checkpoints.py capture --api-url $API
--api-key $KEY --out anchors/$TENANT.jsonl` and store the JSONL in append-only/WORM storage
outside the DB; verify offline with `anchor_checkpoints.py verify --file ... --public-key ...`.

## 7. Day-2 operations

- **Monitoring**: scrape `GET /metrics` (admin key) and probe `/readyz`; follow
  `docs/operations/DASHBOARDS_ALERTS.md`.
- **Compromise runbook**: `POST /api/v1/components/{id}/trust {state: COMPROMISED}` → review
  `GET /api/v1/impact/components/{id}` → open investigation → export + verify evidence →
  recover + re-run with `rerun_of` → `RE-CERTIFIED` (`OPERATIONS.md` §3).
- **Retention**: schedule `POST /api/v1/admin/retention/run?dry_run=true` then enforce, or
  `backend.app.maintenance.retention.run_retention_job()`.
- **Compliance report**: `python scripts/compliance_report.py --api-url $API --api-key $KEY
  --format markdown --out report.md` (or console `/app/reports`; Professional/Enterprise).
- **Backups**: `scripts/pg_restore_drill.py` (PostgreSQL) or `scripts/backup_restore.py`
  (SQLite) with chain verification; back up keys separately.

## 8. Honest gaps to disclose before the pilot starts

- No independent penetration test, SOC 2 / ISO 27001 audit or certification; compliance docs
  are readiness mapping only.
- Provider SDK integrations and OIDC SSO are stub-verified, not live-tested here.
- A fully compromised client host can fabricate plausible events; no TEE/host attestation.
- Hash chains detect DB-only tampering; external anchoring is operator-managed.
- No SAML/SCIM, WebAuthn/passkeys, per-project RBAC, or KMS/HSM signing.
- No built-in alerting stack or OpenTelemetry export; metrics are in-process per instance.
- No SLA/HA packaging; PostgreSQL 16 is validated but not tuned beyond defaults.
- Invoices/billing: no payment processing exists; plan switch is an admin hook only.

## 9. Support, feedback and escalation

- **Detection feedback (in-product):** `POST /api/v1/detections/{id}/feedback` (or Security
  Centre buttons) — stored with the finding and audited; this is the tuning dataset.
- **Repository issues / feature requests:** `.github/ISSUE_TEMPLATE/bug_report.yml` and
  `feature_request.yml`; include version (`GET /healthz`), deployment mode and reproduction.
- **Security vulnerabilities:** do **not** open a public issue — use the private security
  advisory process in `SECURITY.md` (3 business-day acknowledgement target, 14-day mitigation
  plan target for critical/high; no bug bounty).
- **Pilot cadence:** check-ins at weeks 1, 3 and 6 using the questions in
  `docs/business/FEEDBACK_SYSTEM.md`; written disposition for every feedback item.
- **Contacts:** named pilot lead and technical owner recorded in the one-page pilot agreement;
  no other support channels are staffed yet.
