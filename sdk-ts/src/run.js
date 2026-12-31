/**
 * Run context — per-execution collection state (module-level current run, like the
 * Python SDK's ContextVar; use `withRun`/`childRun` to scope it).
 */
import { randomBytes, randomUUID } from "node:crypto";

import { CollectorClient } from "./client.js";
import { documentRefs, hashContent } from "./redaction.js";

const state = {
  client: null,
  agentRef: "unknown-agent",
  agentVersion: null,
  captureContent: false,
  sampleRate: 1,
  environment: null,
  project: null,
  current: null,
};

/**
 * Configure the global collector. HTTP mode (endpoint + apiKey) or embedded sink
 * (async/sync function receiving event batches — used by tests and offline tools).
 */
export function init(options = {}) {
  const client = new CollectorClient({
    endpoint: options.endpoint,
    apiKey: options.apiKey,
    sink: options.sink,
    timeout: options.timeout,
    maxBuffer: options.maxBuffer,
    maxRetries: options.maxRetries,
    backoffBase: options.backoffBase,
    spoolPath: options.spoolPath,
  });
  state.client = client;
  state.agentRef = options.agentRef ?? "unknown-agent";
  state.agentVersion = options.agentVersion ?? null;
  state.captureContent = Boolean(options.captureContent);
  state.sampleRate = Math.min(1, Math.max(0, Number(options.sampleRate ?? 1)));
  state.environment = options.environment ?? null;
  state.project = options.project ?? null;
  return client;
}

export function getClient() {
  if (!state.client) throw new Error("aegistrace.init() was not called");
  return state.client;
}

export function currentRun() {
  return state.current;
}

function hexId() {
  return randomBytes(8).toString("hex");
}

export class RunContext {
  constructor({
    agentRef,
    agentVersion,
    runId,
    rerunOf,
    traceId,
    parentRunId,
    environment,
    project,
    sample,
  } = {}) {
    this.runId = runId || hexId();
    this.traceId = traceId || hexId();
    this.agentRef = agentRef || state.agentRef;
    this.agentVersion = agentVersion ?? state.agentVersion;
    this.sampled = sample === undefined || sample === null
      ? Math.random() < state.sampleRate
      : Boolean(sample);
    this._seq = 0;
    this.finished = false;
    this._client = getClient();
    if (!this.sampled) return;
    const started = {
      agent_ref: this.agentRef,
      agent_version: this.agentVersion,
      trace_id: this.traceId,
    };
    const env = environment ?? state.environment;
    const proj = project ?? state.project;
    if (env) started.environment = env;
    if (proj) started.project = proj;
    if (rerunOf) started.rerun_of = rerunOf;
    if (parentRunId) started.parent_execution_id = parentRunId;
    this.emit("execution.started", started);
  }

  get client() {
    return this._client;
  }

  nextSeq() {
    this._seq += 1;
    return this._seq;
  }

  emit(kind, payload, externalId = null) {
    if (!this.sampled) return;
    this._client.emit({
      kind,
      execution_external_id: externalId || this.runId,
      event_id: randomUUID().replaceAll("-", ""),
      schema_version: "2",
      ts: new Date().toISOString(),
      payload,
    });
  }

  recordStep(kind, target, { digest = null, meta = null, version = null, durationMs = null } = {}) {
    const payload = { seq: this.nextSeq(), kind, target };
    if (digest) payload.digest = digest;
    if (version) payload.version = version;
    const extra = { ...(meta || {}) };
    if (durationMs !== null && durationMs !== undefined) {
      extra.duration_ms = Math.round(durationMs * 1000) / 1000;
    }
    if (Object.keys(extra).length) payload.meta = extra;
    this.emit("step.ended", payload);
    return payload;
  }

  recordDocuments(refs) {
    this.emit("component.observed", {
      kind: "document",
      name: "retrieved-documents",
      meta: { documents: refs },
    });
  }

  declareDependency(source, target, relation = null) {
    const payload = { source, target };
    if (relation) payload.relation = relation;
    this.emit("component.dependency", payload);
  }

  /** Record an exception without leaking its message (type + hash only). */
  recordError(err) {
    const name = (err && err.name) || "Error";
    const message = err && err.message !== undefined ? err.message : String(err);
    this.recordStep("custom", `exception:${name}`, {
      meta: { error_type: name, error_hash: hashContent(String(message)) },
    });
  }

  recordOutput(output, { outputKind = "text", outputId = null } = {}) {
    const digest = hashContent(output);
    const payload = { digest, output_kind: outputKind };
    if (outputId) payload.output_id = outputId;
    if (state.captureContent && typeof output === "string") payload.content = output;
    this.emit("output.produced", payload);
    return digest;
  }

  pinPrompt(role, content) {
    const digest = hashContent(content);
    this.emit("prompt.pinned", { role, hash: digest });
    return digest;
  }

  async finish(status = "completed") {
    if (this.finished || !this.sampled) {
      this.finished = true;
      return;
    }
    this.finished = true;
    this.emit("execution.finished", { status }, this.runId);
    await this._client.flush();
  }
}

export function startRun(options = {}) {
  const ctx = new RunContext(options);
  state.current = ctx;
  return ctx;
}

export function endRun() {
  state.current = null;
}

export function pinPrompt(role, content) {
  const ctx = state.current;
  return ctx ? ctx.pinPrompt(role, content) : null;
}

/**
 * Run `fn(ctx)` inside a traced execution; finishes with "completed" or records the
 * error and finishes "failed". Returns fn's result and rethrows on error.
 */
export async function withRun(fn, options = {}) {
  const previous = state.current;
  const ctx = new RunContext(options);
  state.current = ctx;
  try {
    const result = await fn(ctx);
    if (!ctx.finished) await ctx.finish("completed");
    return result;
  } catch (err) {
    if (!ctx.finished) {
      if (ctx.sampled) ctx.recordError(err);
      await ctx.finish("failed");
    }
    throw err;
  } finally {
    state.current = previous;
  }
}

/** Agent-to-agent / sub-agent execution linked to the current run (shared trace id). */
export async function childRun(fn, options = {}) {
  const parent = state.current;
  const ctx = new RunContext({
    ...options,
    traceId: options.traceId ?? (parent ? parent.traceId : undefined),
    parentRunId: options.parentRunId ?? (parent ? parent.runId : undefined),
  });
  state.current = ctx;
  try {
    const result = await fn(ctx);
    if (!ctx.finished) await ctx.finish("completed");
    return result;
  } catch (err) {
    if (!ctx.finished) {
      if (ctx.sampled) ctx.recordError(err);
      await ctx.finish("failed");
    }
    throw err;
  } finally {
    state.current = parent;
  }
}

/**
 * Record a timed step around an async function; exceptions are recorded (type + hash)
 * and rethrown. `handle.recordDocuments(docs)` attaches retrieved-document references.
 *
 *   await step(ctx, "tool", "tool:search", { digest: "sha256:..." }, async (s) => {
 *     s.recordDocuments(docs);
 *     return await search(q);
 *   });
 */
export async function step(ctx, kind, target, optionsOrFn, maybeFn) {
  let options = {};
  let fn = optionsOrFn;
  if (optionsOrFn !== null && typeof optionsOrFn === "object") {
    options = optionsOrFn;
    fn = maybeFn;
  }
  const startedAt = performance.now();
  const documents = [];
  const handle = {
    recordDocuments(docs) {
      documents.push(...documentRefs(docs));
      return handle;
    },
  };
  let error = null;
  try {
    return await fn(handle);
  } catch (err) {
    error = err;
    throw err;
  } finally {
    if (ctx && !ctx.finished) {
      const meta = { ...(options.meta || {}) };
      if (documents.length) meta.documents = documents;
      if (error) {
        meta.error_type = error.name || "Error";
        meta.error_hash = hashContent(String(error.message ?? error));
      }
      ctx.recordStep(kind, target, {
        digest: options.digest || null,
        meta: Object.keys(meta).length ? meta : null,
        version: options.version || null,
        durationMs: performance.now() - startedAt,
      });
    }
  }
}

/** Decorator-style wrapper: returns an async function traced as its own execution. */
export function trace(fn, options = {}) {
  return async function traced(...args) {
    return withRun((ctx) => fn(ctx, ...args), options);
  };
}
