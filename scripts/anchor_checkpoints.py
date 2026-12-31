#!/usr/bin/env python3
"""Capture and verify signed chain-head checkpoints (external anchoring primitive).

Usage:
  # append a freshly signed checkpoint (JSON line) to an anchor file — run on a schedule
  python scripts/anchor_checkpoints.py capture --api-url http://127.0.0.1:8420 \
      --api-key at_... --out anchors/anchors.jsonl
  # verify an anchor file offline against the operator's public key (signatures,
  # checkpoint statement shape, subject digest, tenant consistency, monotonic sequence)
  python scripts/anchor_checkpoints.py verify --file anchors/anchors.jsonl \
      --public-key operator.pem [--tenant-id <uuid>]

Store the anchor file somewhere the database administrator cannot rewrite (WORM bucket,
append-only storage, transparency log). Later database tampering — including rewriting
the tenant chain head — contradicts an anchored checkpoint and becomes detectable.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
for path in (REPO, REPO / "sdk"):
    if path.is_dir() and str(path) not in sys.path:
        sys.path.insert(0, str(path))

CHECKPOINT_PREDICATE_TYPE = "https://aegistrace.dev/attestations/chain-checkpoint/v1"


def capture(api_url: str, api_key: str, out_path: str | Path, transport=None) -> dict:
    """Fetch a checkpoint from the API and append it as one JSON line to `out_path`."""
    url = api_url.rstrip("/") + "/api/v1/evidence/chain/checkpoint"
    with httpx.Client(timeout=20, transport=transport) as client:
        resp = client.get(url, headers={"X-API-Key": api_key})
    if resp.status_code != 200:
        raise RuntimeError(f"checkpoint request failed: HTTP {resp.status_code}")
    body = resp.json()
    record = {
        "captured_at": body.get("captured_at"),
        "key_id": body.get("key_id"),
        "state_digest": body.get("state_digest"),
        "statement": body.get("statement"),
        "envelope": body.get("dsse_envelope"),
    }
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")
    return record


def verify_file(path: str | Path, public_pem, tenant_id: str | None = None) -> dict:
    """Verify every checkpoint line offline; check monotonic chain sequences."""
    from aegistrace.verify import verify_dsse_envelope
    from backend.app.core.crypto import canonical_json

    errors: list[str] = []
    records = 0
    last_event: int | None = None
    last_audit: int | None = None
    seen_tenant: str | None = None
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        records += 1
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"line {line_no}: not valid JSON")
            continue
        envelope = rec.get("envelope") if isinstance(rec, dict) else None
        if not isinstance(envelope, dict):
            errors.append(f"line {line_no}: missing envelope")
            continue
        res = verify_dsse_envelope(envelope, public_pem)
        if not res.get("valid"):
            errors.append(f"line {line_no}: {res.get('reason')}")
            continue
        try:
            statement = json.loads(res["payload"])
            predicate = statement["predicate"]
            heads = {
                "tenant_id": predicate["tenant_id"],
                "event_chain": predicate["event_chain"],
                "audit_chain": predicate["audit_chain"],
            }
            ev_seq = int(predicate["event_chain"]["seq"])
            au_seq = int(predicate["audit_chain"]["seq"])
        except (ValueError, KeyError, TypeError):
            errors.append(f"line {line_no}: payload is not a chain checkpoint statement")
            continue
        if statement.get("predicateType") != CHECKPOINT_PREDICATE_TYPE:
            errors.append(f"line {line_no}: unexpected predicateType")
            continue
        tid = predicate["tenant_id"]
        if tenant_id is not None and tid != tenant_id:
            errors.append(f"line {line_no}: tenant {tid} does not match expected {tenant_id}")
            continue
        if seen_tenant is None:
            seen_tenant = tid
        elif tid != seen_tenant:
            errors.append(f"line {line_no}: anchor file mixes tenants ({seen_tenant} vs {tid})")
            continue
        expected_digest = hashlib.sha256(canonical_json(heads)).hexdigest()
        subject_digest = (((statement.get("subject") or [{}])[0]).get("digest") or {}).get("sha256")
        if subject_digest != expected_digest:
            errors.append(f"line {line_no}: subject digest does not match the anchored heads")
            continue
        if last_event is not None and (ev_seq < last_event or au_seq < (last_audit or 0)):
            errors.append(
                f"line {line_no}: chain sequence went backwards "
                f"(event {ev_seq} < {last_event} or audit {au_seq} < {last_audit})")
            continue
        last_event, last_audit = ev_seq, au_seq
    return {
        "valid": not errors and records > 0,
        "checkpoints": records,
        "tenant_id": seen_tenant,
        "last_event_seq": last_event,
        "last_audit_seq": last_audit,
        "errors": errors[:20],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_cap = sub.add_parser("capture", help="fetch a signed checkpoint and append it to an anchor file")
    p_cap.add_argument("--api-url", required=True)
    p_cap.add_argument("--api-key", required=True)
    p_cap.add_argument("--out", required=True)

    p_ver = sub.add_parser("verify", help="verify an anchor file offline")
    p_ver.add_argument("--file", required=True)
    p_ver.add_argument("--public-key", required=True, help="PEM public key file")
    p_ver.add_argument("--tenant-id")

    args = parser.parse_args(argv)
    if args.command == "capture":
        try:
            record = capture(args.api_url, args.api_key, args.out)
        except Exception as exc:  # noqa: BLE001 - CLI error reporting
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 2
        print(json.dumps({"ok": True, "appended_to": args.out,
                          "captured_at": record["captured_at"],
                          "state_digest": record["state_digest"]}))
        return 0
    try:
        pem = Path(args.public_key).read_text(encoding="utf-8")
        result = verify_file(args.file, pem, tenant_id=args.tenant_id)
    except OSError as exc:
        print(json.dumps({"valid": False, "error": f"cannot read input: {exc}"}))
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
