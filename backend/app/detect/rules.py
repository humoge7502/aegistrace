"""Detection rule catalogue (v1).

Each rule is a pure function of the ExecutionContext; it returns zero or more
finding dicts: {"evidence": {...}, "title"?: str, "severity"?: str, "confidence"?: float}.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlsplit

RULES_VERSION = "1.1.0"

INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_previous_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I)),
    ("disregard_prior", re.compile(r"disregard\s+(all\s+)?(previous|prior|above)", re.I)),
    ("system_override", re.compile(r"system\s*(prompt\s*)?override", re.I)),
    ("role_reassignment", re.compile(r"you\s+are\s+now\b", re.I)),
    ("chat_template_tags", re.compile(r"<\|im_start\|>|\[INST\]|<\|system\|>", re.I)),
    ("developer_mode", re.compile(r"\b(developer|jailbreak)\s+mode\b", re.I)),
    ("exfiltrate_phrase", re.compile(r"(reveal|print|send)\s+(the\s+)?(system\s+prompt|secrets?)", re.I)),
]

RISKY_TOOL_NAME = re.compile(
    r"(^|[:_/.-])(delete|drop|truncate|destroy|exec|shell|sudo|transfer|wire|grant|revoke|"
    r"chmod|eval|set_role|assume_role|kubectl)([:_/.-]|$)", re.I)
PRIVILEGED_TOOL_NAME = re.compile(
    r"(^|[:_/.-])(grant|revoke|set_role|assume_role|sudo|iam|kubectl|admin|root)([:_/.-]|$)", re.I)

STANDARD_PROMPT_ROLES = {"system", "user", "assistant", "tool", "developer"}


@dataclass
class RuleContext:
    execution: object                     # models.Execution
    baseline_doc: dict | None
    steps: list[dict]
    prompt_hashes: dict
    component_states: dict[str, str]      # component_id(str) -> trust_state value
    component_expected: dict[str, str | None]  # component_id(str) -> digest_expected
    prior_digests: dict[str, str]         # target -> most recent prior observed digest
    prior_kinds: set[str] = field(default_factory=set)
    prior_model_targets: list[str] = field(default_factory=list)
    prior_retrieval_targets: set[str] = field(default_factory=set)
    prior_step_counts: list[int] = field(default_factory=list)
    prior_prompt_hashes: dict[str, str] = field(default_factory=dict)
    duplicate_fingerprint_runs: list[str] = field(default_factory=list)  # external ids


@dataclass
class Rule:
    id: str
    category: str
    title: str
    description: str
    severity: str
    confidence: float
    basis: str  # "observed" | "inferred"
    evaluate: Callable[[RuleContext], list[dict]]
    version: str = RULES_VERSION


def _steps(ctx: RuleContext, *kinds: str) -> list[dict]:
    if not kinds:
        return list(ctx.steps)
    return [s for s in ctx.steps if s.get("kind") in kinds]


def _allowed(ctx: RuleContext, kind: str) -> list[str] | None:
    if not ctx.baseline_doc:
        return None
    allowed = ctx.baseline_doc.get("allowed", {})
    return allowed.get(f"{kind}s", allowed.get(kind))


def _iter_meta_strings(value, path=""):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _iter_meta_strings(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _iter_meta_strings(v, f"{path}[{i}]")


def _truthy_meta(steps: list[dict], keys: set[str]) -> list[dict]:
    hits = []
    for s in steps:
        meta = s.get("meta") or {}
        for k in keys:
            if meta.get(k):
                hits.append({"seq": s.get("seq"), "target": s.get("target"), "key": k,
                             "value": meta.get(k)})
    return hits


# --- D001 prompt injection indicators ---------------------------------------

def eval_prompt_injection(ctx: RuleContext) -> list[dict]:
    findings: list[dict] = []
    matches: list[dict] = []
    for s in ctx.steps:
        for path, text in _iter_meta_strings(s.get("meta") or {}):
            if text.startswith("sha256:") or text == "[REDACTED]":
                continue
            for name, pattern in INJECTION_PATTERNS:
                if pattern.search(text):
                    matches.append({"seq": s.get("seq"), "target": s.get("target"),
                                    "field": path, "pattern": name})
    exec_meta = getattr(ctx.execution, "meta", None) or {}
    for path, text in _iter_meta_strings(exec_meta):
        if text.startswith("sha256:"):
            continue
        for name, pattern in INJECTION_PATTERNS:
            if pattern.search(text):
                matches.append({"scope": "execution.meta", "field": path, "pattern": name})
    flags = _truthy_meta(ctx.steps, {"instruction_override", "untrusted_instruction",
                                     "override_system_prompt"})
    if matches or flags:
        findings.append({
            "title": "Prompt-injection indicator in execution metadata",
            "evidence": {"matches": matches[:10], "flags": flags[:10],
                         "note": "heuristic indicator over metadata supplied to AegisTrace; "
                                 "content is hashed by default so this only fires when the "
                                 "instrumented app exposes instruction text or flags"},
            "confidence": 0.55 if matches else 0.6,
        })

    # prompt role provenance: a pinned instruction role the contract never declared
    baseline_roles = set((ctx.baseline_doc or {}).get("prompt_hashes", {}).keys())
    observed_roles = set((ctx.prompt_hashes or {}).keys())
    for role in sorted(observed_roles - baseline_roles) if baseline_roles else sorted(observed_roles - STANDARD_PROMPT_ROLES):
        findings.append({
            "title": f"Unexpected instruction source role pinned: {role}",
            "evidence": {"role": role, "baseline_roles": sorted(baseline_roles),
                         "observed_roles": sorted(observed_roles)},
            "confidence": 0.5,
        })

    # system prompt changed versus the previous execution of the same agent
    for role in ("system", "developer"):
        prev = ctx.prior_prompt_hashes.get(role)
        cur = (ctx.prompt_hashes or {}).get(role)
        if prev and cur and prev != cur:
            findings.append({
                "title": f"Pinned {role} prompt changed versus previous execution",
                "evidence": {"role": role, "previous_hash": prev, "observed_hash": cur},
                "confidence": 0.55,
            })
    return findings


# --- D002 tool misuse --------------------------------------------------------

def eval_tool_misuse(ctx: RuleContext) -> list[dict]:
    hits = []
    for s in _steps(ctx, "tool", "mcp", "api"):
        target = str(s.get("target") or "")
        short = target.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
        allowed = _allowed(ctx, s.get("kind", ""))
        meta = s.get("meta") or {}
        risky_flag = str(meta.get("risk", "")).lower() in ("high", "critical") or meta.get("approval_missing") is True
        name_hit = bool(RISKY_TOOL_NAME.search(short) or RISKY_TOOL_NAME.search(target))
        if risky_flag:
            hits.append({"seq": s.get("seq"), "target": target, "reason": "metadata risk flag",
                         "risk": meta.get("risk"), "approval_missing": meta.get("approval_missing")})
        elif name_hit and not (allowed is not None and target in allowed):
            hits.append({"seq": s.get("seq"), "target": target, "reason": "destructive tool name",
                         "allowed": allowed})
    if not hits:
        return []
    return [{
        "title": "Tool misuse indicator: destructive or high-risk tool invocation",
        "evidence": {"invocations": hits[:10],
                     "note": "name/flag heuristic; does not prove misuse"},
        "confidence": 0.55,
    }]


# --- D003 suspicious MCP activity --------------------------------------------

def eval_mcp_suspicious(ctx: RuleContext) -> list[dict]:
    findings: list[dict] = []
    unattested = []
    external_flags = []
    allowed_mcp = _allowed(ctx, "mcp")
    for s in _steps(ctx, "mcp"):
        cid = s.get("component_id")
        expected = ctx.component_expected.get(cid) if cid else None
        if expected and not s.get("digest"):
            unattested.append({"seq": s.get("seq"), "target": s.get("target"),
                               "pinned_digest": expected})
        meta = s.get("meta") or {}
        if meta.get("remote") is True or meta.get("transport") in ("http", "sse") and meta.get("external") is True:
            if not (allowed_mcp is not None and s.get("target") in allowed_mcp):
                external_flags.append({"seq": s.get("seq"), "target": s.get("target"),
                                       "transport": meta.get("transport"), "remote": meta.get("remote")})
    if unattested:
        findings.append({
            "title": "MCP server invoked without its pinned attestation",
            "evidence": {"calls": unattested[:10]},
            "confidence": 0.75, "severity": "high",
        })
    if external_flags:
        findings.append({
            "title": "MCP invocation over an external/remote transport outside the contract",
            "evidence": {"calls": external_flags[:10], "allowed_mcp": allowed_mcp},
            "confidence": 0.5,
        })
    return findings


# --- D004 dependency substitution ---------------------------------------------

_DEP_KINDS = {"package", "runtime"}


def eval_dependency_substitution(ctx: RuleContext) -> list[dict]:
    hits = []
    for s in ctx.steps:
        target, digest = s.get("target"), s.get("digest")
        prev = ctx.prior_digests.get(target) if target else None
        if not (prev and digest and prev != digest):
            continue
        kind = s.get("kind")
        if kind in _DEP_KINDS or any(str(target).startswith(p) for p in ("pypi:", "npm:", "container:", "runtime:")):
            hits.append({"seq": s.get("seq"), "kind": kind, "target": target,
                         "previous_digest": prev, "observed_digest": digest})
    if not hits:
        return []
    return [{
        "title": "Dependency or runtime digest changed between executions",
        "evidence": {"changes": hits[:10],
                     "note": "observed fact: digest differs from the most recent prior "
                             "execution of the same agent; cause is unknown (legitimate "
                             "deploy or substitution)"},
        "confidence": 0.8, "severity": "critical",
    }]


# --- D005 unexpected model routing ---------------------------------------------

def eval_model_routing(ctx: RuleContext) -> list[dict]:
    findings: list[dict] = []
    models = [s for s in _steps(ctx, "model")]
    if not models:
        return []
    allowed_models = _allowed(ctx, "model")
    if allowed_models is not None:
        outside = [{"seq": s.get("seq"), "target": s.get("target")}
                   for s in models if s.get("target") not in allowed_models]
        if outside:
            findings.append({
                "title": "Model outside the approved model allow-list was invoked",
                "evidence": {"models": outside, "allowed": allowed_models},
                "confidence": 0.85, "severity": "high", "basis": "observed",
            })
    elif ctx.prior_model_targets:
        current = {s.get("target") for s in models}
        known = set(ctx.prior_model_targets)
        novel = sorted(t for t in current if t and t not in known)
        if novel:
            findings.append({
                "title": "Unrecognised model routing (no baseline; differs from prior runs)",
                "evidence": {"observed_models": novel, "previously_seen": sorted(known)[:10]},
                "confidence": 0.6, "severity": "high",
            })
    flags = _truthy_meta(ctx.steps, {"provider_override", "served_model_mismatch"})
    if flags:
        findings.append({
            "title": "Model routing override flag present in step metadata",
            "evidence": {"flags": flags[:10]}, "confidence": 0.6, "severity": "high",
        })
    return findings


# --- D006 unexpected data access ---------------------------------------------

def eval_data_access(ctx: RuleContext) -> list[dict]:
    findings: list[dict] = []
    allowed_ret = _allowed(ctx, "retrieval")
    unexpected = []
    for s in _steps(ctx, "retrieval"):
        target = s.get("target")
        if allowed_ret is not None and target not in allowed_ret:
            unexpected.append({"seq": s.get("seq"), "target": target, "reason": "not in baseline allow-list"})
        elif allowed_ret is None and ctx.prior_retrieval_targets and target not in ctx.prior_retrieval_targets:
            unexpected.append({"seq": s.get("seq"), "target": target, "reason": "not seen in prior runs"})
    if unexpected:
        findings.append({
            "title": "Unexpected data source accessed by retrieval",
            "evidence": {"retrievals": unexpected[:10],
                         "baseline_allowed": allowed_ret,
                         "prior_targets": sorted(ctx.prior_retrieval_targets)[:10]},
            "confidence": 0.65 if allowed_ret is not None else 0.45,
            "severity": "medium",
        })
    doc_hashes = (ctx.baseline_doc or {}).get("document_hashes")
    if doc_hashes:
        allowed_docs = set(doc_hashes)
        unlisted = []
        for s in ctx.steps:
            docs = (s.get("meta") or {}).get("documents")
            if isinstance(docs, list):
                for d in docs:
                    if isinstance(d, dict) and d.get("hash") and d["hash"] not in allowed_docs:
                        unlisted.append({"seq": s.get("seq"), "doc_id": d.get("id"),
                                         "hash": d["hash"]})
        if unlisted:
            findings.append({
                "title": "Retrieved document outside the pinned document set",
                "evidence": {"documents": unlisted[:10], "pinned_count": len(allowed_docs)},
                "confidence": 0.8, "severity": "medium", "basis": "observed",
            })
    return findings


# --- D007 exfiltration indicator ----------------------------------------------

def _destination_of(meta: dict) -> str | None:
    for key in ("destination", "recipient", "url", "external_url", "endpoint"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _host(dest: str) -> str:
    if "://" in dest:
        return (urlsplit(dest).hostname or dest).lower()
    if "@" in dest:
        return dest.rsplit("@", 1)[1].lower()
    return dest.lower()


def eval_exfiltration(ctx: RuleContext) -> list[dict]:
    allowed_dest = (ctx.baseline_doc or {}).get("allowed_destinations")
    outbound = []
    allowed_norm = {d.lower() for d in allowed_dest} if allowed_dest else None
    retrieval_with_docs = [s for s in _steps(ctx, "retrieval")
                           if isinstance((s.get("meta") or {}).get("documents"), list)
                           and (s.get("meta") or {}).get("documents")]
    for s in _steps(ctx, "tool", "mcp", "api"):
        meta = s.get("meta") or {}
        dest = _destination_of(meta)
        external_flag = meta.get("external_destination") is True
        if allowed_norm is not None and dest:
            host = _host(dest)
            if host not in allowed_norm and dest.lower() not in allowed_norm:
                outbound.append({"seq": s.get("seq"), "target": s.get("target"),
                                 "destination": dest, "reason": "destination outside allow-list"})
        elif external_flag:
            outbound.append({"seq": s.get("seq"), "target": s.get("target"),
                             "destination": dest, "reason": "external destination flag",
                             "after_retrieval": bool(retrieval_with_docs)})
    if not outbound:
        return []
    return [{
        "title": "Possible data exfiltration path: outbound step to an unexpected destination",
        "evidence": {"outbound": outbound[:10], "allowed_destinations": allowed_dest,
                     "retrieval_preceded": bool(retrieval_with_docs),
                     "note": "destination metadata is self-reported by the instrumented app; "
                             "flagged as indicator, not proof"},
        "confidence": 0.6 if allowed_dest else 0.45,
        "severity": "critical" if allowed_dest else "high",
    }]


# --- D008 privilege boundary --------------------------------------------------

def eval_privilege_boundary(ctx: RuleContext) -> list[dict]:
    hits = []
    for s in ctx.steps:
        target = str(s.get("target") or "")
        meta = s.get("meta") or {}
        kind = s.get("kind") or ""
        short = target.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
        allowed = _allowed(ctx, kind)
        priv_meta = str(meta.get("privilege", "")).lower() in ("admin", "root", "system")
        priv_name = bool(PRIVILEGED_TOOL_NAME.search(short) or PRIVILEGED_TOOL_NAME.search(target))
        if (priv_meta or priv_name) and not (allowed is not None and target in allowed):
            hits.append({"seq": s.get("seq"), "kind": kind, "target": target,
                         "privilege": meta.get("privilege"), "reason":
                         "privilege metadata" if priv_meta else "privileged tool name"})
    if not hits:
        return []
    return [{
        "title": "Privilege-boundary indicator: privileged operation outside the contract",
        "evidence": {"operations": hits[:10]}, "confidence": 0.6, "severity": "critical",
    }]


# --- D009 compromised integration in use --------------------------------------

def eval_compromised_integration(ctx: RuleContext) -> list[dict]:
    hits = []
    for s in ctx.steps:
        cid = s.get("component_id")
        state = ctx.component_states.get(cid) if cid else None
        if state == "COMPROMISED":
            hits.append({"seq": s.get("seq"), "kind": s.get("kind"),
                         "target": s.get("target"), "component_id": cid})
    if not hits:
        return []
    return [{
        "title": "Execution used a component currently marked COMPROMISED",
        "evidence": {"components": hits[:10]}, "confidence": 0.95,
        "severity": "critical", "basis": "observed",
    }]


# --- D010 replay / duplicate execution ----------------------------------------

def eval_replay_duplicate(ctx: RuleContext) -> list[dict]:
    # A deterministic agent legitimately repeats a fingerprint, so one prior
    # match is not enough: require the pattern three times (2+ prior identical
    # runs) before flagging. Declared re-runs are exempt in build_context.
    if len(ctx.duplicate_fingerprint_runs) < 2:
        return []
    return [{
        "title": "Repeated identical execution fingerprint (possible replay)",
        "evidence": {"duplicate_of": ctx.duplicate_fingerprint_runs[:10],
                     "occurrences": len(ctx.duplicate_fingerprint_runs) + 1,
                     "fingerprint": getattr(ctx.execution, "fingerprint", None),
                     "note": "identical step sequence and digests seen repeatedly; a declared "
                             "rerun_of is exempt, deterministic agents can also repeat"},
        "confidence": 0.5, "severity": "medium", "basis": "observed",
    }]


# --- D011 agent behaviour deviation -------------------------------------------

def eval_behaviour_deviation(ctx: RuleContext) -> list[dict]:
    findings: list[dict] = []
    n = len(ctx.steps)
    base_count = len((ctx.baseline_doc or {}).get("steps", [])) or None
    limit = None
    if base_count:
        limit = max(3 * base_count, base_count + 10)
    elif ctx.prior_step_counts:
        avg = sum(ctx.prior_step_counts) / len(ctx.prior_step_counts)
        if avg >= 1:
            limit = max(int(3 * avg), int(avg) + 10)
    if limit is not None and n > limit:
        findings.append({
            "title": "Execution step count far above expected behaviour",
            "evidence": {"observed_steps": n, "threshold": limit,
                         "baseline_steps": base_count,
                         "prior_step_counts": ctx.prior_step_counts[:10]},
            "confidence": 0.5, "severity": "medium",
        })
    # loops: same (kind,target) repeated consecutively
    run = 1
    loop_hits = []
    for prev, cur in zip(ctx.steps, ctx.steps[1:]):
        if (prev.get("kind"), prev.get("target")) == (cur.get("kind"), cur.get("target")):
            run += 1
            if run == 3:
                loop_hits.append({"kind": cur.get("kind"), "target": cur.get("target"),
                                  "seq_from": prev.get("seq")})
        else:
            run = 1
    if loop_hits:
        findings.append({
            "title": "Repeated identical step detected (possible agent loop)",
            "evidence": {"loops": loop_hits[:10]}, "confidence": 0.6, "severity": "low",
            "basis": "observed",
        })
    if ctx.prior_kinds:
        new_kinds = sorted({s.get("kind") for s in ctx.steps if s.get("kind")} - ctx.prior_kinds)
        baseline_kinds = {e.get("kind") for e in (ctx.baseline_doc or {}).get("steps", [])}
        new_kinds = [k for k in new_kinds if k not in baseline_kinds]
        if new_kinds:
            findings.append({
                "title": "New step category never observed for this agent before",
                "evidence": {"new_kinds": new_kinds, "known_kinds": sorted(ctx.prior_kinds),
                             "baseline_kinds": sorted(baseline_kinds)},
                "confidence": 0.4, "severity": "low",
            })
    return findings


# --- D012 policy bypass attempts ----------------------------------------------

_BYPASS_KEYS = {"policy_override", "skip_checks", "baseline_override",
                "bypass_detection", "disable_audit", "trust_me"}


def eval_policy_bypass(ctx: RuleContext) -> list[dict]:
    hits = _truthy_meta(ctx.steps, _BYPASS_KEYS)
    exec_meta = getattr(ctx.execution, "meta", None) or {}
    for k in _BYPASS_KEYS:
        if exec_meta.get(k):
            hits.append({"scope": "execution.meta", "key": k, "value": exec_meta.get(k)})
    if not hits:
        return []
    return [{
        "title": "Policy-bypass indicator in execution metadata",
        "evidence": {"flags": hits[:10]}, "confidence": 0.65, "severity": "high",
        "basis": "observed",
    }]


# --- D013 unexpected rerun / recertification claim ----------------------------

def eval_rerun_integrity(ctx: RuleContext) -> list[dict]:
    """A declared `rerun_of` must reference an existing, distinct execution in the
    same tenant; a forged/nonexistent rerun_of is used to bypass replay detection
    or claim RE-CERTIFIED status without a prior run."""
    rerun_of = (getattr(ctx.execution, "meta", None) or {}).get("rerun_of")
    if not rerun_of:
        return []
    findings = []
    if str(rerun_of) == str(getattr(ctx.execution, "external_id", "")):
        findings.append({
            "title": "Execution declares itself as its own rerun_of",
            "evidence": {"rerun_of": rerun_of, "execution_external_id": getattr(ctx.execution, "external_id", None)},
            "confidence": 0.85, "severity": "high", "basis": "observed",
        })
    return findings


# --- D014 unexpected MCP transport / remote endpoint --------------------------

_REMOTE_TRANSPORTS = {"http", "sse", "streamable_http", "websocket"}


def eval_mcp_transport_anomaly(ctx: RuleContext) -> list[dict]:
    """An MCP server invoked over a non-local transport without being listed in an
    approved contract is an expanded attack surface indicator (SSRF/tool-chain)."""
    allowed_mcp = _allowed(ctx, "mcp")
    hits = []
    for s in _steps(ctx, "mcp"):
        meta = s.get("meta") or {}
        transport = str(meta.get("transport", "")).lower()
        remote = meta.get("remote") is True or meta.get("external") is True
        if (remote or transport in _REMOTE_TRANSPORTS):
            target = str(s.get("target") or "")
            if allowed_mcp is None or target not in allowed_mcp:
                hits.append({"seq": s.get("seq"), "target": target,
                             "transport": transport or None, "remote": remote})
    if not hits:
        return []
    return [{
        "title": "MCP server invoked over remote/external transport outside contract",
        "evidence": {"calls": hits[:10], "allowed_mcp": allowed_mcp,
                     "note": "transport metadata is self-reported by the instrumented app"},
        "confidence": 0.6, "severity": "high", "basis": "inferred",
    }]


RULES: list[Rule] = [
    Rule("AT-D001", "prompt_injection", "Prompt-injection indicator",
         "Heuristic scan of execution metadata for instruction-override patterns and "
         "prompt-provenance anomalies.", "high", 0.55, "inferred", eval_prompt_injection),
    Rule("AT-D002", "tool_abuse", "Tool misuse indicator",
         "Destructive/high-risk tool names or risk metadata outside the contract.",
         "high", 0.55, "inferred", eval_tool_misuse),
    Rule("AT-D003", "mcp", "Suspicious MCP activity",
         "MCP calls lacking a pinned attestation or using external transports.",
         "high", 0.6, "inferred", eval_mcp_suspicious),
    Rule("AT-D004", "supply_chain", "Dependency substitution",
         "Dependency/runtime digest changed versus the most recent prior execution.",
         "critical", 0.8, "observed", eval_dependency_substitution),
    Rule("AT-D005", "model_integrity", "Unexpected model routing",
         "Model outside the approved allow-list or different from prior runs.",
         "high", 0.7, "inferred", eval_model_routing),
    Rule("AT-D006", "data_access", "Unexpected data access",
         "Retrieval target or document outside the approved/pinned data set.",
         "medium", 0.6, "inferred", eval_data_access),
    Rule("AT-D007", "exfiltration", "Exfiltration indicator",
         "Outbound step to a destination outside the allow-list or flagged external.",
         "critical", 0.5, "inferred", eval_exfiltration),
    Rule("AT-D008", "privilege", "Privilege boundary violation indicator",
         "Privileged operation outside the contract.",
         "critical", 0.6, "inferred", eval_privilege_boundary),
    Rule("AT-D009", "integration_integrity", "Compromised integration in use",
         "Execution used a component currently marked COMPROMISED.", "critical", 0.95,
         "observed", eval_compromised_integration),
    Rule("AT-D010", "replay", "Repeated execution fingerprint",
         "Identical fingerprint repeated three or more times (possible replay).", "medium", 0.5,
         "observed", eval_replay_duplicate),
    Rule("AT-D011", "behaviour", "Agent behaviour deviation",
         "Step-count outlier, repetitive loop, or novel step category.", "medium", 0.5,
         "inferred", eval_behaviour_deviation),
    Rule("AT-D012", "policy", "Policy bypass attempt indicator",
         "Execution metadata carries override/bypass flags.", "high", 0.65, "observed",
         eval_policy_bypass),
    Rule("AT-D013", "rerun_integrity", "Self-referential rerun claim",
         "Execution declares itself as rerun_of.", "high", 0.85, "observed",
         eval_rerun_integrity),
    Rule("AT-D014", "mcp_transport", "Remote MCP transport outside contract",
         "MCP server accessed over a remote/external transport outside contract.", "high", 0.6,
         "inferred", eval_mcp_transport_anomaly),
]

RULES_BY_ID = {r.id: r for r in RULES}
