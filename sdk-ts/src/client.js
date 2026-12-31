/**
 * Collector client — batched event delivery (HTTP) or embedded sink.
 *
 * Fail-safe behaviour mirrors the Python SDK: on transport failure events stay buffered
 * locally (bounded), are optionally persisted to a JSONL spool file, and are retried
 * with exponential backoff. Permanent 4xx responses are dropped with a warning (they are
 * not retried and do not poison the spool). Unreported executions are UNKNOWN
 * server-side — the backend never silently trusts missing provenance (ADR-003).
 */
import { existsSync, mkdirSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

const PERMANENT = new Set([400, 401, 403, 404, 422]);

export class CollectorClient {
  constructor({
    endpoint = null,
    apiKey = null,
    sink = null,
    timeout = 5000,
    maxBuffer = 10000,
    maxRetries = 3,
    backoffBase = 50,
    spoolPath = null,
  } = {}) {
    if (!sink && !(endpoint && apiKey)) {
      throw new Error("provide endpoint+apiKey or an embedded sink");
    }
    this.endpoint = (endpoint || "").replace(/\/+$/, "");
    this.apiKey = apiKey;
    this.sink = sink;
    this.timeout = Math.max(1, Number(timeout) || 5000);
    this.maxBuffer = Math.max(1, Number(maxBuffer) || 10000);
    this.maxRetries = Math.max(1, Number(maxRetries) || 3);
    this.backoffBase = Math.max(0, Number(backoffBase) || 0);
    this.spoolPath = spoolPath;
    this.lastError = null;
    this._buffer = [];
    this._queue = Promise.resolve(); // serialises flushes so ordering is preserved
  }

  /** Undelivered events: in-memory buffer plus any spooled events awaiting resend. */
  pending() {
    return this._buffer.length + (this.spoolPath ? this._readSpool().length : 0);
  }

  /** Buffer one event; drops the oldest when the buffer is full (bounded memory). */
  emit(event) {
    if (this._buffer.length >= this.maxBuffer) this._buffer.shift();
    this._buffer.push(event);
  }

  /** Force-send buffered events; resolves with the number still pending. */
  async flush() {
    const run = this._queue.then(() => this._flushOnce());
    this._queue = run.then(() => undefined, () => undefined);
    return run;
  }

  async _flushOnce() {
    const batch = this._buffer;
    this._buffer = [];
    if (this.sink) {
      if (batch.length) await this.sink(batch);
      return this.pending();
    }
    if (batch.length === 0 && !this._hasSpool()) return this.pending();
    await this._post(batch);
    return this.pending();
  }

  _hasSpool() {
    return Boolean(this.spoolPath) && existsSync(this.spoolPath);
  }

  _readSpool() {
    if (!this._hasSpool()) return [];
    try {
      const events = [];
      for (const line of readFileSync(this.spoolPath, "utf8").split("\n")) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        try {
          events.push(JSON.parse(trimmed));
        } catch {
          // skip corrupt line
        }
      }
      return events.slice(-this.maxBuffer);
    } catch {
      return [];
    }
  }

  _writeSpool(events) {
    if (!this.spoolPath) return;
    try {
      mkdirSync(dirname(this.spoolPath), { recursive: true });
      const trimmed = events.slice(-this.maxBuffer);
      writeFileSync(
        this.spoolPath,
        trimmed.map((e) => JSON.stringify(e)).join("\n") + (trimmed.length ? "\n" : ""),
        "utf8",
      );
    } catch {
      // spool is best-effort; the in-memory buffer is still the source of truth
    }
  }

  _clearSpool() {
    if (!this._hasSpool()) return;
    try {
      unlinkSync(this.spoolPath);
    } catch {
      // ignore
    }
  }

  async _sleep(ms) {
    await new Promise((resolve) => setTimeout(resolve, ms));
  }

  _flushFailure(combined, lastError) {
    // Persist to the spool when configured (drained on the next flush); otherwise requeue
    // in memory (bounded). Doing both would send every event twice.
    if (this.spoolPath) {
      this._writeSpool(combined);
    } else {
      this._buffer = [...combined, ...this._buffer].slice(-this.maxBuffer);
    }
    this.lastError = lastError || new Error("collector delivery failed");
  }

  async _post(batch) {
    const spooled = this.spoolPath ? this._readSpool() : [];
    const combined = [...spooled, ...batch].slice(-this.maxBuffer);
    let lastError = null;
    for (let attempt = 0; attempt < this.maxRetries; attempt += 1) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeout);
      try {
        const resp = await fetch(`${this.endpoint}/api/v1/events/batch`, {
          method: "POST",
          headers: { "X-API-Key": this.apiKey, "Content-Type": "application/json" },
          body: JSON.stringify({ events: combined }),
          signal: controller.signal,
        });
        if (PERMANENT.has(resp.status)) {
          const text = await resp.text().catch(() => "");
          const message =
            `aegistrace: collector rejected ${combined.length} event(s) with HTTP ${resp.status} ` +
            `(not retried): ${text.slice(0, 160)}`;
          if (typeof process !== "undefined" && typeof process.emitWarning === "function") {
            process.emitWarning(message, "AegisTraceWarning");
          } else {
            console.warn(message);
          }
          this._clearSpool();
          return;
        }
        if (resp.ok) {
          this._clearSpool();
          lastError = null;
          return;
        }
        lastError = new Error(`collector returned HTTP ${resp.status}`);
      } catch (err) {
        lastError = err;
      } finally {
        clearTimeout(timer);
      }
      if (attempt + 1 < this.maxRetries && this.backoffBase > 0) {
        await this._sleep(this.backoffBase * 2 ** attempt);
      }
    }
    this._flushFailure(combined, lastError);
  }

  /** Flush and release resources. */
  async close() {
    await this.flush();
  }
}
