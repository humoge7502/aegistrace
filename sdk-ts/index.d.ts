/** AegisTrace TypeScript/Node SDK type declarations. */

export type AegisEvent = {
  kind: string;
  execution_external_id: string | null;
  event_id: string;
  schema_version: string;
  ts: string;
  payload: Record<string, unknown>;
};

export type Sink = (batch: AegisEvent[]) => void | Promise<void>;

export type ClientOptions = {
  endpoint?: string | null;
  apiKey?: string | null;
  sink?: Sink | null;
  timeout?: number;
  maxBuffer?: number;
  maxRetries?: number;
  backoffBase?: number;
  spoolPath?: string | null;
};

export type InitOptions = ClientOptions & {
  agentRef?: string;
  agentVersion?: string | null;
  captureContent?: boolean;
  sampleRate?: number;
  environment?: string | null;
  project?: string | null;
};

export declare class CollectorClient {
  constructor(options?: ClientOptions);
  endpoint: string;
  apiKey: string | null;
  sink: Sink | null;
  timeout: number;
  maxBuffer: number;
  maxRetries: number;
  backoffBase: number;
  spoolPath: string | null;
  lastError: Error | null;
  pending(): number;
  emit(event: AegisEvent): void;
  flush(): Promise<number>;
  close(): Promise<void>;
}

export type RunOptions = {
  agentRef?: string;
  agentVersion?: string | null;
  runId?: string;
  rerunOf?: string;
  traceId?: string;
  parentRunId?: string;
  environment?: string | null;
  project?: string | null;
  sample?: boolean;
};

export type StepOptions = {
  digest?: string | null;
  meta?: Record<string, unknown> | null;
  version?: string | null;
  durationMs?: number | null;
};

export type OutputOptions = { outputKind?: string; outputId?: string | null };
export type DocumentRef = { id: string; hash: string };
export type StepHandle = { recordDocuments(docs: unknown[]): StepHandle };

export declare class RunContext {
  constructor(options?: RunOptions);
  runId: string;
  traceId: string;
  agentRef: string;
  agentVersion: string | null;
  sampled: boolean;
  finished: boolean;
  readonly client: CollectorClient;
  nextSeq(): number;
  emit(kind: string, payload: Record<string, unknown>, externalId?: string | null): void;
  recordStep(kind: string, target: string, options?: StepOptions): Record<string, unknown>;
  recordDocuments(refs: DocumentRef[]): void;
  declareDependency(
    source: Record<string, unknown>,
    target: Record<string, unknown>,
    relation?: string | null,
  ): void;
  recordError(err: unknown): void;
  recordOutput(output: unknown, options?: OutputOptions): string;
  pinPrompt(role: string, content: unknown): string;
  finish(status?: string): Promise<void>;
}

export declare function init(options?: InitOptions): CollectorClient;
export declare function getClient(): CollectorClient;
export declare function currentRun(): RunContext | null;
export declare function startRun(options?: RunOptions): RunContext;
export declare function endRun(): void;
export declare function pinPrompt(role: string, content: unknown): string | null;
export declare function withRun<T>(fn: (ctx: RunContext) => Promise<T> | T, options?: RunOptions): Promise<T>;
export declare function childRun<T>(fn: (ctx: RunContext) => Promise<T> | T, options?: RunOptions): Promise<T>;
export declare function step<T>(
  ctx: RunContext,
  kind: string,
  target: string,
  fn: (handle: StepHandle) => Promise<T> | T,
): Promise<T>;
export declare function step<T>(
  ctx: RunContext,
  kind: string,
  target: string,
  options: StepOptions,
  fn: (handle: StepHandle) => Promise<T> | T,
): Promise<T>;
export declare function trace<T extends (...args: never[]) => unknown>(
  fn: (ctx: RunContext, ...args: Parameters<T>) => Promise<ReturnType<T>> | ReturnType<T>,
  options?: RunOptions,
): (...args: Parameters<T>) => Promise<Awaited<ReturnType<T>>>;

export declare function canonicalJson(value: unknown): string;
export declare function sha256Hex(data: string | Uint8Array): string;
export declare function hashContent(content: unknown): string;
export declare function documentRefs(documents: unknown[]): DocumentRef[];
export declare const VERSION: string;
