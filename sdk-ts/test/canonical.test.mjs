// Cross-language golden canonical JSON/hash vectors (T-001).
// The same fixture is consumed by backend/tests/test_golden_vectors.py.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { canonicalJson, hashContent, sha256Hex } from "../src/redaction.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const fixture = path.resolve(here, "../../tests/golden/canonical_vectors.json");
const vectors = JSON.parse(readFileSync(fixture, "utf8"));

test("TS SDK matches shared golden canonical vectors", () => {
  assert.ok(vectors.length >= 4);
  for (const v of vectors) {
    assert.equal(hashContent(v.input), v.sha256, `${v.name}: hashContent`);
    if (typeof v.canonical_json === "string") {
      const raw = canonicalJson(v.input);
      assert.equal(raw, v.canonical_json, `${v.name}: canonicalJson`);
      assert.equal(`sha256:${sha256Hex(Buffer.from(raw, "utf8"))}`, v.canonical_json_sha256, `${v.name}: digest`);
    }
  }
});

test("TS golden hash is key-order independent", () => {
  const a = hashContent({ b: 1, a: 2, nested: { z: true, y: null } });
  const b = hashContent({ nested: { y: null, z: true }, a: 2, b: 1 });
  assert.equal(a, b);
});
