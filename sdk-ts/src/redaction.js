/**
 * Redaction helpers — hash-by-default content handling (ADR-005).
 * Parity with the Python SDK (`sdk/aegistrace/redaction.py`) for strings, integers,
 * booleans, null and objects built from them. Float formatting differs between
 * Python's json.dumps and JSON.stringify (e.g. 1.0 vs 1) — avoid floats in hashed
 * objects when cross-language digest equality matters.
 */
import { createHash } from "node:crypto";

function sorted(value) {
  if (Array.isArray(value)) return value.map(sorted);
  if (value !== null && typeof value === "object") {
    const out = {};
    for (const key of Object.keys(value).sort()) {
      const v = value[key];
      if (v === undefined || typeof v === "function" || typeof v === "symbol") continue;
      out[key] = sorted(v);
    }
    return out;
  }
  return value;
}

/** Canonical JSON: sorted keys, no whitespace, UTF-8 (mirrors backend canonical_json). */
export function canonicalJson(value) {
  return JSON.stringify(sorted(value));
}

export function sha256Hex(data) {
  return createHash("sha256").update(data).digest("hex");
}

/** Return "sha256:<hex>" for a string, object/array (canonical JSON) or other value. */
export function hashContent(content) {
  let data;
  if (typeof content === "string") {
    data = Buffer.from(content, "utf8");
  } else if (content !== null && typeof content === "object") {
    data = Buffer.from(canonicalJson(content), "utf8");
  } else {
    data = Buffer.from(String(content), "utf8");
  }
  return "sha256:" + sha256Hex(data);
}

/** Convert retrieved documents to minimal references (id + hash). */
export function documentRefs(documents) {
  return documents.map((doc, i) => {
    if (doc !== null && typeof doc === "object" && !Array.isArray(doc)) {
      const text = doc.text !== undefined ? doc.text : (doc.content !== undefined ? doc.content : "");
      return {
        id: String(doc.id !== undefined ? doc.id : `doc-${i}`),
        hash: hashContent(text),
      };
    }
    return { id: `doc-${i}`, hash: hashContent(doc) };
  });
}
