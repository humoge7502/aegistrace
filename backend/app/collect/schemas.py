"""Event envelope schemas for collector ingestion.

The SDK emits a small, stable event vocabulary (see domain.enums.EventKind).
All events carry: kind, execution_external_id (except where noted), ts, payload.
Raw content is hashed by the SDK; the backend re-sanitizes as defense in depth.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class EventIn(BaseModel):
    kind: str = Field(pattern=r"^(execution\.started|execution\.finished|step\.started|step\.ended|component\.observed|component\.dependency|output\.produced|prompt\.pinned)$")
    execution_external_id: str | None = Field(default=None, max_length=80)
    event_id: str | None = Field(default=None, max_length=80)  # client idempotency key
    schema_version: str = Field(default="1", max_length=16)
    ts: str | None = None  # ISO-8601; server time used if absent
    payload: dict = Field(default_factory=dict)

    @field_validator("execution_external_id", "event_id")
    @classmethod
    def _no_control_characters(cls, value: str | None) -> str | None:
        # NUL and other control characters are rejected at the boundary: PostgreSQL text
        # columns cannot store NUL (psycopg raises -> 500), and ids have no legitimate
        # need for control characters.
        if value is not None and any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("must not contain control characters")
        return value


class EventBatchIn(BaseModel):
    events: list[EventIn] = Field(min_length=1, max_length=1000)


class BaselineStepIn(BaseModel):
    seq: int
    kind: str
    target: str
    digest: str | None = None
    version: str | None = None


class BaselineIn(BaseModel):
    agent_ref: str
    agent_version: str | None = None
    environment: str | None = None
    mode: str = "sequence"  # sequence | allowed_set | policy_only
    steps: list[BaselineStepIn] = Field(default_factory=list)
    allowed: dict[str, list[str]] = Field(default_factory=dict)
    component_digests: dict[str, str] = Field(default_factory=dict)
    prompt_hashes: dict[str, str] = Field(default_factory=dict)
    allowed_destinations: list[str] = Field(default_factory=list)
    document_hashes: list[str] = Field(default_factory=list)
    policy_id: str | None = None


class TrustChangeIn(BaseModel):
    state: str  # TrustState value, e.g. COMPROMISED / TRUSTED
    reason: str
    new_digest: str | None = None
    compromised_since: str | None = None  # ISO-8601, optional exposure window start


class IncidentActionIn(BaseModel):
    action: str = Field(pattern=r"^(contain|recover|resolve|rerun_note)$")
    reason: str = ""
    new_digest: str | None = None


class ApiKeyCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(pattern=r"^(admin|operator|agent|viewer)$")
    description: str | None = Field(default=None, max_length=240)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class DetectionFeedbackIn(BaseModel):
    status: str = Field(pattern=r"^(acknowledged|false_positive|resolved|open)$")
    note: str = Field(default="", max_length=2000)


class InvestigationCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=8000)
    severity: str = Field(default="medium", pattern=r"^(info|low|medium|high|critical)$")
    root_component_id: str | None = None


class InvestigationUpdateIn(BaseModel):
    status: str | None = Field(default=None, pattern=r"^(open|active|contained|resolved)$")
    description: str | None = Field(default=None, max_length=8000)
    severity: str | None = Field(default=None, pattern=r"^(info|low|medium|high|critical)$")


class InvestigationNoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=8000)


class OrgSettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    allow_content: bool | None = None
    require_approvals: bool | None = None


class PolicySimulationIn(BaseModel):
    deviations: list[dict] = Field(default_factory=list)  # [{"severity": "high"}]
    detections: list[dict] = Field(default_factory=list)  # [{"severity": "high", "confidence": 0.8}]
    has_baseline: bool = True
    has_steps: bool = True
