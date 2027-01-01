"""SQLAlchemy ORM models — the AegisTrace relational causal graph.

Design notes (see docs/decisions/ADR-001..003):
- Nodes are typed references to existing entities (components / executions /
  outputs); edges live in a single `edges` table and are traversed with
  recursive CTEs, supported identically on SQLite and PostgreSQL.
- Every row is tenant-scoped. Tenancy is enforced in the query layer, not by
  relying on client-supplied ids.
- Raw events and audit rows are hash-chained per tenant (`chain_seq`, `prev_hash`,
  `entry_hash`); the tenant row holds the chain head and, after retention pruning,
  the floor anchor.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from backend.app.domain.enums import (
    ApprovalStatus,
    AuthProvider,
    CertStatus,
    ComponentKind,
    DetectionBasis,
    DetectionStatus,
    EdgeKind,
    EventKind,
    ExecutionStatus,
    FingerprintMode,
    IncidentStatus,
    IngestJobStatus,
    IntegrityKind,
    InvestigationStatus,
    KeyStatus,
    NodeKind,
    PolicyAction,
    Role,
    Severity,
    TrustState,
    UserStatus,
)

GENESIS_HASH = "genesis"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    # plan boundary (billing-ready; no payment processing is wired in)
    plan: Mapped[str] = mapped_column(String(32), default="community")
    # org settings: {"retention_days": int|None, "allow_content": bool|None,
    #                "require_approvals": bool|None}
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    # per-tenant hash-chain heads (raw events, audit log)
    event_chain_seq: Mapped[int] = mapped_column(Integer, default=0)
    event_chain_head: Mapped[str] = mapped_column(String(80), default=GENESIS_HASH)
    event_chain_floor_seq: Mapped[int] = mapped_column(Integer, default=0)
    event_chain_floor_hash: Mapped[str] = mapped_column(String(80), default=GENESIS_HASH)
    audit_chain_seq: Mapped[int] = mapped_column(Integer, default=0)
    audit_chain_head: Mapped[str] = mapped_column(String(80), default=GENESIS_HASH)
    audit_chain_floor_seq: Mapped[int] = mapped_column(Integer, default=0)
    audit_chain_floor_hash: Mapped[str] = mapped_column(String(80), default=GENESIS_HASH)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    api_keys: Mapped[list["ApiKey"]] = relationship(back_populates="tenant")


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(12))
    role: Mapped[Role] = mapped_column(Enum(Role, native_enum=False))
    description: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rotated_from_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    tenant: Mapped[Tenant] = relationship(back_populates="api_keys")


class SigningKey(Base):
    """Registry of certificate-signing keys (ed25519). Private key material lives
    on disk / KMS and is never stored in the database or exposed via the API."""

    __tablename__ = "signing_keys"

    key_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    algorithm: Mapped[str] = mapped_column(String(20), default="ed25519")
    public_pem: Mapped[str] = mapped_column(Text)
    private_key_file: Mapped[str | None] = mapped_column(String(240), nullable=True)
    status: Mapped[KeyStatus] = mapped_column(Enum(KeyStatus, native_enum=False), default=KeyStatus.ACTIVE)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class Policy(Base):
    __tablename__ = "policies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    # rules: {"on_critical": "untrust", "on_high": "degrade", "no_baseline": "unknown",
    #         "quarantine_outputs": true, "certify_trusted": true, "compromised_propagation": "all_history"}
    rules: Mapped[dict] = mapped_column(JSON, default=dict)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PolicyRevision(Base):
    """Append-only history of policy edits (who changed what, when)."""

    __tablename__ = "policy_revisions"
    __table_args__ = (Index("ix_policy_revisions_policy_rev", "policy_id", "revision", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("policies.id"), index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    rules: Mapped[dict] = mapped_column(JSON, default=dict)
    actor: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Component(Base):
    """A provenance entity participating in executions (model, tool, MCP server...)."""

    __tablename__ = "components"
    __table_args__ = (
        Index("ix_components_tenant_kind_name_version", "tenant_id", "kind", "name", "version", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    kind: Mapped[ComponentKind] = mapped_column(Enum(ComponentKind, native_enum=False))
    name: Mapped[str] = mapped_column(String(240))
    version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    digest_expected: Mapped[str | None] = mapped_column(String(80))
    digest_observed: Mapped[str | None] = mapped_column(String(80))
    trust_state: Mapped[TrustState] = mapped_column(Enum(TrustState, native_enum=False), default=TrustState.UNKNOWN)
    state_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Baseline(Base):
    """The expected execution contract for an agent (ADR-003)."""

    __tablename__ = "baselines"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    agent_ref: Mapped[str] = mapped_column(String(240), index=True)
    agent_version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    mode: Mapped[FingerprintMode] = mapped_column(Enum(FingerprintMode, native_enum=False), default=FingerprintMode.SEQUENCE)
    # doc: {"steps": [{"seq":1,"kind":"model","target":"...","digest":"sha256:.."}],
    #       "allowed": {"tools": [...], "mcp": [...], "retrieval": [...], "model": [...]},
    #       "component_digests": {"mcp://crm": "sha256:..."},
    #       "prompt_hashes": {"system": "sha256:..."},
    #       "allowed_destinations": ["api.internal.example"], "document_hashes": ["sha256:..."]}
    doc: Mapped[dict] = mapped_column(JSON, default=dict)
    policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("policies.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Execution(Base):
    __tablename__ = "executions"
    __table_args__ = (
        Index("ix_executions_tenant_external", "tenant_id", "external_id", unique=True),
        Index("ix_executions_tenant_started", "tenant_id", "started_at"),
        Index("ix_executions_tenant_agent_started", "tenant_id", "agent_ref", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(80), index=True)  # SDK-provided run id
    baseline_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("baselines.id"), nullable=True)
    agent_ref: Mapped[str] = mapped_column(String(240), index=True)
    agent_version: Mapped[str | None] = mapped_column(String(120), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    project: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    trace_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    parent_external_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[ExecutionStatus] = mapped_column(Enum(ExecutionStatus, native_enum=False), default=ExecutionStatus.RUNNING)
    trust_state: Mapped[TrustState] = mapped_column(Enum(TrustState, native_enum=False), default=TrustState.UNKNOWN)
    # steps: [{"seq":1,"kind":"model","target":"...","digest":"sha256:..","ts":"...","meta":{}}]
    steps: Mapped[list] = mapped_column(JSON, default=list)
    fingerprint: Mapped[str | None] = mapped_column(String(80))  # sha256 over canonical steps
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class Output(Base):
    __tablename__ = "outputs"
    __table_args__ = (
        Index("ix_outputs_tenant_external", "tenant_id", "external_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    execution_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("executions.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(60), default="text")
    digest: Mapped[str] = mapped_column(String(80))  # sha256 of output content
    trust_state: Mapped[TrustState] = mapped_column(Enum(TrustState, native_enum=False), default=TrustState.UNKNOWN)
    quarantined: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    execution: Mapped[Execution] = relationship()


class Edge(Base):
    """A causal edge. Directions: execution -step-> component, execution -produced-> output,
    component -depends_on-> component."""

    __tablename__ = "edges"
    __table_args__ = (
        Index("ix_edges_dst", "tenant_id", "dst_kind", "dst_id"),
        Index("ix_edges_src", "tenant_id", "src_kind", "src_id"),
        Index("ix_edges_exec", "tenant_id", "execution_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    src_kind: Mapped[NodeKind] = mapped_column(Enum(NodeKind, native_enum=False))
    src_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    dst_kind: Mapped[NodeKind] = mapped_column(Enum(NodeKind, native_enum=False))
    dst_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    kind: Mapped[EdgeKind] = mapped_column(Enum(EdgeKind, native_enum=False))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("executions.id"), nullable=True)
    seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expected: Mapped[bool] = mapped_column(Boolean, default=True)  # False => deviation edge
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RawEvent(Base):
    """Append-only raw event log (source of truth for replay/audit), hash-chained per tenant."""

    __tablename__ = "raw_events"
    __table_args__ = (
        Index("ix_raw_events_tenant_event_id", "tenant_id", "event_id", unique=True),
        Index("ix_raw_events_tenant_chain_seq", "tenant_id", "chain_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    execution_external_id: Mapped[str | None] = mapped_column(String(80), index=True)
    event_id: Mapped[str | None] = mapped_column(String(80), nullable=True)  # client idempotency key
    kind: Mapped[EventKind] = mapped_column(Enum(EventKind, native_enum=False))
    payload: Mapped[dict] = mapped_column(JSON)
    schema_version: Mapped[str] = mapped_column(String(16), default="1")
    event_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    chain_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prev_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    entry_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)


class IntegrityEvent(Base):
    """An expected-vs-observed deviation (or other integrity signal)."""

    __tablename__ = "integrity_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("executions.id"), nullable=True, index=True)
    kind: Mapped[IntegrityKind] = mapped_column(Enum(IntegrityKind, native_enum=False))
    severity: Mapped[Severity] = mapped_column(Enum(Severity, native_enum=False))
    title: Mapped[str] = mapped_column(String(240))
    expected: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    observed: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TrustDecision(Base):
    """Explainable trust-state assignment for any subject (component/execution/output)."""

    __tablename__ = "trust_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    subject_kind: Mapped[NodeKind] = mapped_column(Enum(NodeKind, native_enum=False), index=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    state: Mapped[TrustState] = mapped_column(Enum(TrustState, native_enum=False))
    reason: Mapped[str] = mapped_column(Text)
    # evidence: {"integrity_event_ids": [...], "chain": [{"from":..,"to":..,"kind":..}, ...],
    #            "policy": "...", "incident_id": "...", "detection_ids": [...]}
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    decided_by: Mapped[str] = mapped_column(String(60), default="trust-engine")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Detection(Base):
    """A runtime threat-detection finding. `basis` separates observed facts from
    inferred risks; `confidence` is explicit and never a probability claim."""

    __tablename__ = "detections"
    __table_args__ = (
        Index("ix_detections_tenant_fingerprint", "tenant_id", "fingerprint"),
        Index("ix_detections_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("executions.id"), nullable=True, index=True)
    rule_id: Mapped[str] = mapped_column(String(60), index=True)
    rule_version: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(60), index=True)
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[Severity] = mapped_column(Enum(Severity, native_enum=False))
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    basis: Mapped[DetectionBasis] = mapped_column(Enum(DetectionBasis, native_enum=False))
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[DetectionStatus] = mapped_column(Enum(DetectionStatus, native_enum=False), default=DetectionStatus.OPEN)
    fingerprint: Mapped[str] = mapped_column(String(80))
    feedback: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Certificate(Base):
    """Signed AI Trust Certificate (in-toto Statement v1 layout, ADR-004)."""

    __tablename__ = "certificates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    execution_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("executions.id"), index=True)
    serial: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # "ATC-<hex>"
    statement: Mapped[dict] = mapped_column(JSON)  # the in-toto statement (unsigned form)
    signature: Mapped[str] = mapped_column(String(200))  # base64 Ed25519 over canonical JSON
    # DSSE (PAE) signature over the same statement payload; enables DSSE-envelope verification.
    dsse_signature: Mapped[str | None] = mapped_column(String(200), nullable=True)
    alg: Mapped[str] = mapped_column(String(20), default="ed25519")
    key_id: Mapped[str] = mapped_column(String(80))
    status: Mapped[CertStatus] = mapped_column(Enum(CertStatus, native_enum=False), default=CertStatus.ACTIVE)
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    title: Mapped[str] = mapped_column(String(240))
    severity: Mapped[Severity] = mapped_column(Enum(Severity, native_enum=False), default=Severity.HIGH)
    status: Mapped[IncidentStatus] = mapped_column(Enum(IncidentStatus, native_enum=False), default=IncidentStatus.OPEN)
    root_component_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("components.id"), nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QuarantineAction(Base):
    __tablename__ = "quarantine_actions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("incidents.id"), nullable=True)
    target_kind: Mapped[NodeKind] = mapped_column(Enum(NodeKind, native_enum=False))
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    action: Mapped[PolicyAction] = mapped_column(Enum(PolicyAction, native_enum=False))
    result: Mapped[str] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Investigation(Base):
    """An investigator-owned case tying detections, executions and notes together."""

    __tablename__ = "investigations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    title: Mapped[str] = mapped_column(String(240))
    description: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[Severity] = mapped_column(Enum(Severity, native_enum=False), default=Severity.MEDIUM)
    status: Mapped[InvestigationStatus] = mapped_column(Enum(InvestigationStatus, native_enum=False), default=InvestigationStatus.OPEN)
    root_component_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("components.id"), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), default="operator")
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    # optional AI-generated interpretation of the stored report: {summary, model, generated_at, ...}
    ai_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InvestigationNote(Base):
    __tablename__ = "investigation_notes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    investigation_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("investigations.id"), index=True)
    author: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_tenant_chain_seq", "tenant_id", "chain_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(120))  # key name / "system"
    action: Mapped[str] = mapped_column(String(120))
    object_kind: Mapped[str] = mapped_column(String(60))
    object_id: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    chain_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prev_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    entry_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)


class UsageDaily(Base):
    """Per-tenant daily usage counters (billing-ready metering; no charging)."""

    __tablename__ = "usage_daily"
    __table_args__ = (Index("ix_usage_daily_tenant_day", "tenant_id", "day", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    day: Mapped[str] = mapped_column(String(10))  # UTC YYYY-MM-DD
    events_ingested: Mapped[int] = mapped_column(Integer, default=0)
    executions_started: Mapped[int] = mapped_column(Integer, default=0)
    outputs_produced: Mapped[int] = mapped_column(Integer, default=0)
    detections_created: Mapped[int] = mapped_column(Integer, default=0)
    certificates_issued: Mapped[int] = mapped_column(Integer, default=0)


class IngestJob(Base):
    """Queued ingestion batch (async ingestion path, horizontally claimable)."""

    __tablename__ = "ingest_jobs"
    __table_args__ = (Index("ix_ingest_jobs_status_created", "status", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    status: Mapped[IngestJobStatus] = mapped_column(Enum(IngestJobStatus, native_enum=False), default=IngestJobStatus.QUEUED)
    events: Mapped[list] = mapped_column(JSON, default=list)
    actor: Mapped[str] = mapped_column(String(120), default="")
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ErasureLog(Base):
    """Authorised deletions (GDPR/DPDP erasure requests) of hash-chained rows.

    Chain verification tolerates gaps only for sequence numbers recorded here."""

    __tablename__ = "erasure_log"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    target_kind: Mapped[str] = mapped_column(String(40))
    target_ref: Mapped[str] = mapped_column(String(120))
    erased_event_seqs: Mapped[list] = mapped_column(JSON, default=list)
    erased_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    actor: Mapped[str] = mapped_column(String(120), default="admin")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    """A human console user (distinct from machine API keys).

    Email is globally unique to make password login unambiguous without a tenant
    selector (multi-tenant deployments share one login namespace; documented).
    Password hashes use scrypt with a per-user salt (`core/passwords.py`).
    OIDC users may have no local password.
    """

    __tablename__ = "users"
    __table_args__ = (Index("uq_users_tenant_email", "tenant_id", "email", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(240), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[Role] = mapped_column(Enum(Role, native_enum=False), default=Role.VIEWER)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # TOTP MFA: secret is stored (AES-256-GCM encrypted `enc:v1:` value) while enrollment is pending
    # (totp_enabled False) and after activation; recovery codes are stored as SHA-256 hashes.
    totp_secret: Mapped[str | None] = mapped_column(String(256), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_last_used_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recovery_codes: Mapped[list] = mapped_column(JSON, default=list)
    # per-account lockout after repeated failed sign-ins
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auth_provider: Mapped[AuthProvider] = mapped_column(
        Enum(AuthProvider, native_enum=False), default=AuthProvider.LOCAL)
    subject: Mapped[str | None] = mapped_column(String(240), nullable=True)  # OIDC sub
    status: Mapped[UserStatus] = mapped_column(
        Enum(UserStatus, native_enum=False), default=UserStatus.ACTIVE)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserSession(Base):
    """Server-side console session (token is shown once, stored as sha256)."""

    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_agent: Mapped[str] = mapped_column(String(240), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OidcState(Base):
    """Short-lived OIDC authorization-request state (CSRF state + nonce + PKCE)."""

    __tablename__ = "oidc_states"

    state: Mapped[str] = mapped_column(String(120), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(120))
    code_verifier: Mapped[str] = mapped_column(String(120))
    redirect_uri: Mapped[str] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class UserPasskey(Base):
    """WebAuthn / passkey credential bound to a console user (card 002).

    The credential public key is stored as base64url COSE bytes; the private key
    never leaves the authenticator. ``sign_count`` is the authenticator's
    monotonic counter used to detect cloned authenticators.
    """

    __tablename__ = "user_passkeys"
    __table_args__ = (Index("ix_user_passkeys_user", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    credential_id: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    public_key: Mapped[str] = mapped_column(Text)  # base64url COSE public key bytes
    sign_count: Mapped[int] = mapped_column(Integer, default=0)
    transports: Mapped[list] = mapped_column(JSON, default=list)
    name: Mapped[str] = mapped_column(String(120), default="passkey")
    aaguid: Mapped[str] = mapped_column(String(64), default="")
    backed_up: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WebAuthnChallenge(Base):
    """Short-lived single-use WebAuthn ceremony challenge (registration or login)."""

    __tablename__ = "webauthn_challenges"

    challenge: Mapped[str] = mapped_column(String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # "register" | "authenticate"
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    rp_id: Mapped[str] = mapped_column(String(255))
    origin: Mapped[str] = mapped_column(String(400))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SamlState(Base):
    """Short-lived SAML 2.0 AuthnRequest state (single-use request id + relay target)."""

    __tablename__ = "saml_states"

    request_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    relay_state: Mapped[str | None] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ScimGroup(Base):
    """SCIM 2.0 static group (card 003); members hold AegisTrace user UUIDs."""

    __tablename__ = "scim_groups"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    display_name: Mapped[str] = mapped_column(String(200))
    external_id: Mapped[str | None] = mapped_column(String(240), nullable=True)
    member_ids: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PendingAction(Base):
    """Two-person approval request for a high-risk administrative action.

    When `require_approvals` is enabled for a tenant, guarded endpoints refuse to
    execute until a *different* admin key approves the exact payload (matched by
    canonical payload hash). An approved request can be consumed exactly once.
    """

    __tablename__ = "pending_actions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), index=True)
    kind: Mapped[str] = mapped_column(String(60), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    payload_hash: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text, default="")
    requested_by: Mapped[str] = mapped_column(String(120))
    requested_by_key_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    status: Mapped[ApprovalStatus] = mapped_column(
        Enum(ApprovalStatus, native_enum=False), default=ApprovalStatus.PENDING)
    decided_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decided_by_key_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RateLimitCounter(Base):
    """Fixed-window rate-limit counters for multi-instance deployments
    (`AEGISTRACE_RATE_LIMIT_BACKEND=db`). One row per subject per minute window."""

    __tablename__ = "rate_limit_counters"

    bucket: Mapped[str] = mapped_column(String(120), primary_key=True)
    window_start: Mapped[int] = mapped_column(Integer, index=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class MetricSample(Base):
    """Lightweight local metrics store (single-instance; OTel exporter is optional)."""

    __tablename__ = "metric_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), index=True)
    value: Mapped[float] = mapped_column(Float, default=0.0)
    labels: Mapped[dict] = mapped_column(JSON, default=dict)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
