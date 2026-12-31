"""Optional AI-assisted investigation summary — grounded in stored evidence only.

The summariser calls an OpenAI-compatible chat-completions endpoint configured by
`AEGISTRACE_AI_SUMMARY_ENDPOINT` + `AEGISTRACE_AI_SUMMARY_API_KEY`. It never
queries the database itself: the caller passes the deterministic report built from
tenant-scoped rows, and only a trimmed view of that report is sent to the model.

Guardrails:
- disabled unless explicitly configured (no silent outbound calls);
- system prompt forbids inventing events/attribution and requires uncertainty to be
  stated; the output is labelled `ai_generated: true` and stored with the report
  reference it was derived from;
- the tenant is resolved before this module is called, so no cross-tenant context
  can enter the prompt;
- interpretation only — the deterministic report and raw evidence remain the record.
"""

from __future__ import annotations

import json

import httpx

from backend.app.domain import models

MAX_EVIDENCE_CHARS = 60_000
MAX_TIMELINE_EVENTS = 80

SYSTEM_PROMPT = (
    "You are assisting an authorised security investigator reviewing an AegisTrace "
    "investigation report. Use ONLY the supplied evidence JSON. Do not invent events, "
    "timestamps, components, attributions, causal links or certainty. If the evidence "
    "is missing or ambiguous, say so explicitly. Clearly separate observed facts "
    "(marked basis=observed) from heuristic inferences (basis=inferred) and your own "
    "interpretation. Never address other tenants or external data. Produce concise "
    "markdown with the sections: Summary, Key evidence, Uncertainties, Suggested next "
    "steps."
)

DISCLAIMER = (
    "AI-generated interpretation of the stored evidence above. It is not itself "
    "evidence; verify every statement against the deterministic report and raw records."
)


class AiSummaryNotConfigured(RuntimeError):
    pass


class AiSummaryProviderError(RuntimeError):
    pass


def build_evidence_payload(report: dict) -> dict:
    """Trim the deterministic report to the evidence a summariser may see."""
    blast = report.get("blast_radius") or None
    trimmed_blast = None
    if blast:
        trimmed_blast = {
            "component": blast.get("component"),
            "confirmed_executions": blast.get("confirmed_executions"),
            "possible_executions": blast.get("possible_executions"),
            "exposure_window": blast.get("exposure_window"),
            "dependent_components": (blast.get("dependent_components") or [])[:20],
            "outputs": (blast.get("outputs") or [])[:20],
            "certificates": (blast.get("certificates") or [])[:20],
            "remediation": blast.get("remediation"),
            "report": blast.get("report"),
        }
    return {
        "investigation": report.get("investigation"),
        "summary": report.get("summary"),
        "generated_at": report.get("generated_at"),
        "report_version": report.get("report_version"),
        "blast_radius": trimmed_blast,
        "timeline": (report.get("timeline") or [])[:MAX_TIMELINE_EVENTS],
        "remediation": report.get("remediation"),
        "limitations": report.get("limitations"),
    }


def summarize_with_provider(settings, report: dict) -> dict:
    endpoint = getattr(settings, "ai_summary_endpoint", None)
    api_key = getattr(settings, "ai_summary_api_key", None)
    if not endpoint or not api_key:
        raise AiSummaryNotConfigured(
            "AI summary is not configured: set AEGISTRACE_AI_SUMMARY_ENDPOINT and "
            "AEGISTRACE_AI_SUMMARY_API_KEY")

    evidence = build_evidence_payload(report)
    evidence_json = json.dumps(evidence, ensure_ascii=False, default=str)
    if len(evidence_json) > MAX_EVIDENCE_CHARS:
        evidence_json = evidence_json[:MAX_EVIDENCE_CHARS] + "…[truncated]"
    model = getattr(settings, "ai_summary_model", "gpt-4o-mini")
    url = endpoint.rstrip("/") + "/chat/completions"
    try:
        with httpx.Client(timeout=float(getattr(settings, "ai_summary_timeout_seconds", 20.0))) as client:
            resp = client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"},
                json={"model": model, "temperature": 0,
                      "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                   {"role": "user", "content": "Evidence JSON:\n" + evidence_json}]},
            )
    except httpx.HTTPError as exc:
        raise AiSummaryProviderError(f"AI provider request failed: {type(exc).__name__}") from exc
    if resp.status_code >= 400:
        raise AiSummaryProviderError(f"AI provider returned HTTP {resp.status_code}")
    try:
        body = resp.json()
        text = (((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    except (ValueError, AttributeError, IndexError) as exc:
        raise AiSummaryProviderError("AI provider returned an unexpected response shape") from exc
    if not text:
        raise AiSummaryProviderError("AI provider returned an empty summary")

    return {
        "ai_generated": True,
        "model": body.get("model") or model,
        "provider_endpoint": endpoint,
        "generated_at": models.utcnow().isoformat(),
        "summary": text,
        "evidence_refs": {
            "investigation_id": (report.get("investigation") or {}).get("id"),
            "report_generated_at": report.get("generated_at"),
            "report_version": report.get("report_version"),
            "timeline_events_included": len(evidence["timeline"]),
            "truncated_for_context": len(json.dumps(evidence, ensure_ascii=False, default=str)) > MAX_EVIDENCE_CHARS,
        },
        "usage": body.get("usage") or {},
        "disclaimer": DISCLAIMER,
    }
