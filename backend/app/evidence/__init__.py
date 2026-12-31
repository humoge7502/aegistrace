"""Cryptographic evidence: hash chains, signing-key registry, evidence bundles.

Public verification entry points:
- `chain.verify_event_chain` / `chain.verify_audit_chain` — tamper-evident logs
- `keys.*` — signing-key lifecycle (rotation, revocation, resolution)
- `bundle.build_evidence_bundle` — self-contained export for independent verification
"""
