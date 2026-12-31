#!/usr/bin/env python3
"""Build and sign a release manifest for AegisTrace artefacts.

The manifest lists the commit and SHA-256 digests of the SBOM and benchmark result
files. It is wrapped in an in-toto Statement v1 and signed as a DSSE envelope with
the repo's Ed25519 signing key (`AEGISTRACE_SIGNING_KEY_PATH`, `--key`, or the
default `backend/keys/at_ed25519.pem`).

Verify offline with the SDK verifier:

    aegistrace-verify dsse docs/releases/release-manifest.dsse.json --public-key operator.pem

Usage:
    python scripts/sign_release.py --version 0.3.0 [--out docs/releases] [--key PATH] [--key-id ID]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from backend.app.core.crypto import (  # noqa: E402
    DSSE_PAYLOAD_TYPE_INTOTO,
    canonical_json,
    dsse_envelope,
    dsse_sign,
    load_or_create_key,
    public_key_pem,
)

ARTEFACTS = [
    "docs/sbom/aegistrace.cdx.json",
    "docs/benchmarks/attackbench-results.json",
    "docs/benchmarks/detection-bench-results.json",
    "docs/benchmarks/perf-results.json",
]
STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://aegistrace.dev/attestations/release-manifest/v1"


def _git(*args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(REPO), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def file_digest(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest(), path.stat().st_size


def build_manifest(version: str, artefact_paths: list[str] | None = None) -> dict:
    artefacts = []
    for rel in (artefact_paths or ARTEFACTS):
        path = REPO / rel
        if not path.is_file():
            raise FileNotFoundError(f"release artefact missing: {rel}")
        digest, size = file_digest(path)
        artefacts.append({"name": rel, "sha256": digest, "bytes": size})
    dirty = bool(_git("status", "--porcelain"))
    return {
        "manifest_version": "1",
        "product": "aegistrace",
        "version": version,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "commit": _git("rev-parse", "HEAD"),
        "worktree_dirty": dirty,
        "artefacts": artefacts,
    }


def sign_manifest(manifest: dict, key, key_id: str) -> tuple[dict, dict]:
    manifest_bytes = canonical_json(manifest)
    manifest_digest = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    statement = {
        "_type": STATEMENT_TYPE,
        "subject": [{
            "name": f"aegistrace@{manifest['version']}",
            "digest": {"sha256": manifest_digest.removeprefix("sha256:")},
        }],
        "predicateType": PREDICATE_TYPE,
        "predicate": {
            "version": manifest["version"],
            "commit": manifest["commit"],
            "manifest_sha256": manifest_digest,
            "artefacts": manifest["artefacts"],
            "generated_at": manifest["generated_at"],
        },
    }
    payload = canonical_json(statement)
    sig = dsse_sign(key, DSSE_PAYLOAD_TYPE_INTOTO, payload)
    envelope = dsse_envelope(DSSE_PAYLOAD_TYPE_INTOTO, payload, sig, key_id)
    return statement, envelope


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", default=str(REPO / "docs" / "releases"))
    parser.add_argument("--key", default=None)
    parser.add_argument("--key-id", default="aegistrace-release")
    args = parser.parse_args(argv)

    key_path = Path(args.key) if args.key else None
    if key_path is None:
        import os
        env_path = os.environ.get("AEGISTRACE_SIGNING_KEY_PATH")
        key_path = Path(env_path) if env_path else REPO / "backend" / "keys" / "at_ed25519.pem"
    key = load_or_create_key(key_path)
    manifest = build_manifest(args.version)
    statement, envelope = sign_manifest(manifest, key, args.key_id)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "release-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out / "release-statement.json").write_text(json.dumps(statement, indent=2), encoding="utf-8")
    (out / "release-manifest.dsse.json").write_text(json.dumps(envelope, indent=2), encoding="utf-8")
    (out / "release-public-key.pem").write_bytes(public_key_pem(key))
    print(json.dumps({
        "manifest": str(out / "release-manifest.json"),
        "dsse_envelope": str(out / "release-manifest.dsse.json"),
        "public_key": str(out / "release-public-key.pem"),
        "verify": f"aegistrace-verify dsse {out / 'release-manifest.dsse.json'} "
                  f"--public-key {out / 'release-public-key.pem'}",
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
