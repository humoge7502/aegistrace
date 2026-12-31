import Link from "next/link";

import { apiFetch } from "@/lib/api";
import { Card, EmptyState } from "@/components/ui";
import EvidenceClient, { type SigningKey } from "@/components/EvidenceClient";

export default async function EvidencePage() {
  let keys: SigningKey[];
  try {
    keys = await apiFetch<SigningKey[]>("/api/v1/keys");
  } catch (e) {
    return <EmptyState title="Could not load evidence keys" hint={(e as { message?: string }).message} />;
  }
  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-bold tracking-tight">Evidence Centre</h1>
        <p className="mt-1 text-sm text-ink-dim">
          Signing-key registry, tamper-evident hash chains (raw events + audit log) and offline
          verification material. Certificates and per-execution evidence bundles live alongside.
        </p>
      </header>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Signing keys & chain verification" className="lg:col-span-2">
          <EvidenceClient initialKeys={keys} />
        </Card>
        <Card title="Certificates">
          <p className="text-sm text-ink-dim">
            Ed25519-signed in-toto Statements over execution fingerprints. Verify a certificate
            online (signature + revocation + subject match) or offline with aegistrace-verify.
          </p>
          <Link href="/app/certificates" className="mt-3 inline-block text-xs text-accent hover:underline">
            open certificates →
          </Link>
        </Card>
        <Card title="Per-execution evidence bundles">
          <p className="text-sm text-ink-dim">
            Every execution detail page has an <span className="mono">/evidence</span> endpoint that
            returns a signed, self-contained bundle (raw chained events, detections, decisions,
            certificate, attestation) for offline verification.
          </p>
          <Link href="/app/executions" className="mt-3 inline-block text-xs text-accent hover:underline">
            open executions →
          </Link>
        </Card>
      </div>
    </div>
  );
}
