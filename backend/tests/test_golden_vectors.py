"""Cross-language golden vectors (T-001): Python SDK canonical JSON / hash parity with TS SDK.

Both SDKs hash equivalent payloads and must produce identical digests, otherwise
fingerprints/baseline matching would break between Python- and TS-instrumented agents.
The same fixture is consumed by `sdk-ts/test/canonical.test.mjs`.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sdk"))

from aegistrace.redaction import canonical_json, hash_content  # noqa: E402

VECTORS = json.loads((REPO / "tests" / "golden" / "canonical_vectors.json").read_text(encoding="utf-8"))


def test_python_sdk_matches_golden_vectors():
    assert len(VECTORS) >= 4
    for v in VECTORS:
        assert hash_content(v["input"]) == v["sha256"], v["name"]
        if "canonical_json" in v:
            raw = canonical_json(v["input"]).decode("utf-8")
            assert raw == v["canonical_json"], v["name"]
            assert "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest() == v["canonical_json_sha256"], v["name"]


def test_golden_vectors_are_deterministic_and_key_order_independent():
    a = hash_content({"b": 1, "a": 2, "nested": {"z": True, "y": None}})
    b = hash_content({"nested": {"y": None, "z": True}, "a": 2, "b": 1})
    assert a == b
