import test from "node:test";
import assert from "node:assert/strict";

import { canonicalJson, documentRefs, hashContent, sha256Hex } from "../index.js";

// Expected values computed with the Python SDK (`sdk/aegistrace/redaction.py`) so both
// SDKs produce identical digests for the same inputs.
test("canonicalJson sorts keys and keeps unicode raw (parity with Python canonical_json)", () => {
  assert.equal(canonicalJson({ b: [1, 2], a: "héllo" }), '{"a":"héllo","b":[1,2]}');
  assert.equal(
    canonicalJson({ z: { y: 1, x: [true, false, null] } }),
    '{"z":{"x":[true,false,null],"y":1}}',
  );
});

test("hashContent matches Python SDK vectors", () => {
  assert.equal(hashContent("hello"),
    "sha256:2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824");
  assert.equal(hashContent({ b: [1, 2], a: "héllo" }),
    "sha256:b47717b42ed3b3b0b44ae58f0099e9e3fdb725ff6fc4bd54169cc2c8a7e38542");
  assert.equal(hashContent({ z: { y: 1, x: [true, false, null] } }),
    "sha256:6be5d7b39426c17da57830b2474e7d1300297ac4048da9d7e22e7acc82c312fc");
});

test("hashContent is key-order insensitive and covers scalars", () => {
  assert.equal(hashContent({ a: 2, b: 1 }), hashContent({ b: 1, a: 2 }));
  assert.equal(hashContent(5), hashContent("5"));
  assert.equal(hashContent(""), "sha256:" + sha256Hex(""));
  assert.equal(hashContent(true), hashContent("true"));
  assert.notEqual(hashContent("a"), hashContent("b"));
});

test("documentRefs mirrors Python: id + hash of text/content only", () => {
  const refs = documentRefs([{ id: "d1", text: "alpha" }, "beta", { content: "gamma" }]);
  assert.deepEqual(refs, [
    { id: "d1", hash: hashContent("alpha") },
    { id: "doc-1", hash: hashContent("beta") },
    { id: "doc-2", hash: hashContent("gamma") },
  ]);
});
