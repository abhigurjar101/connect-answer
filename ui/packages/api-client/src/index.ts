/**
 * The one transport for API calls from the web apps and mobile (blueprint 13 §2).
 *
 * It understands two response shapes, because the backend is moving between them:
 *
 * - the ApiResponse envelope
 *   `{ success, status, code, message, data, errors: [{ field, code, message }], correlation_id }`,
 *   where `data` is the result and a failure carries field errors;
 * - today's plain responses: the result as the body, and failures as
 *   `{ error: { code, message } }`, `{ error: "text" }` or FastAPI's `{ detail }`.
 *
 * Either way a caller gets the result or a typed `ApiError`.
 */
import { asSentence, trimTrailingSlashes } from "@connect/utilities";

export interface FieldError {
  field: string;
  code: string;
  message: string;
}

export interface ApiEnvelope<T> {
  success: boolean;
  status: number;
  code: string;
  message: string;
  data: T;
  errors: FieldError[];
  correlation_id: string;
}

export const GENERIC_MESSAGE = "That didn't work. Try again in a moment.";
export const UNREACHABLE_MESSAGE =
  "We couldn't reach the server. Check your connection and try again.";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fieldErrors: FieldError[];
  readonly correlationId: string | undefined;

  constructor(
    status: number,
    code: string,
    message: string,
    options: { fieldErrors?: FieldError[]; correlationId?: string } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fieldErrors = options.fieldErrors ?? [];
    this.correlationId = options.correlationId;
  }

  /** True when the request never reached the server. */
  get isNetwork(): boolean {
    return this.status === 0;
  }

  /** The first message for one field, for mapping into form state. */
  fieldMessage(field: string): string | undefined {
    return this.fieldErrors.find((item) => item.field === field)?.message;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Whether a body is the ApiResponse envelope rather than a plain result. */
export function isEnvelope(body: unknown): body is ApiEnvelope<unknown> {
  return (
    isRecord(body) &&
    typeof body.success === "boolean" &&
    typeof body.status === "number" &&
    "data" in body
  );
}

function toFieldErrors(value: unknown): FieldError[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (!isRecord(item)) return [];
    const message = typeof item.message === "string" ? item.message : undefined;
    if (!message) return [];
    return [
      {
        field: typeof item.field === "string" ? item.field : "",
        code: typeof item.code === "string" ? item.code : "invalid",
        message,
      },
    ];
  });
}

/** FastAPI's default validation detail: `[{ loc: ["body", "email"], msg, type }]`. */
function fromDetail(detail: unknown[]): FieldError[] {
  return detail.flatMap((item: unknown) => {
    if (!isRecord(item) || typeof item.msg !== "string") return [];
    const loc = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body") : [];
    return [
      {
        field: loc.join("."),
        code: typeof item.type === "string" ? item.type : "invalid",
        message: item.msg,
      },
    ];
  });
}

/** Builds the error for a failed response from whichever shape it has. */
export function errorFromBody(
  status: number,
  body: unknown,
  options: { correlationId?: string } = {},
): ApiError {
  if (isEnvelope(body)) {
    return new ApiError(status || body.status, body.code || "error", body.message || GENERIC_MESSAGE, {
      fieldErrors: toFieldErrors(body.errors),
      correlationId: body.correlation_id || options.correlationId,
    });
  }
  if (isRecord(body)) {
    const error = body.error;
    if (typeof error === "string") {
      return new ApiError(status, "error", error, options);
    }
    if (isRecord(error) && typeof error.message === "string") {
      return new ApiError(
        status,
        typeof error.code === "string" ? error.code : "error",
        error.message,
        { ...options, fieldErrors: toFieldErrors(error.errors) },
      );
    }
    const detail = body.detail;
    if (typeof detail === "string") return new ApiError(status, "error", detail, options);
    if (Array.isArray(detail)) {
      const fieldErrors = fromDetail(detail);
      return new ApiError(status, "validation_failed", fieldErrors[0]?.message ?? GENERIC_MESSAGE, {
        ...options,
        fieldErrors,
      });
    }
  }
  return new ApiError(status, "error", GENERIC_MESSAGE, options);
}

/**
 * The result of a successful response: the envelope's `data`, or the plain body.
 * An envelope that reports `success: false` with a 2xx status still throws.
 */
export function unwrap<T>(status: number, body: unknown, options: { correlationId?: string } = {}): T {
  if (isEnvelope(body)) {
    if (!body.success) throw errorFromBody(status, body, options);
    return body.data as T;
  }
  return body as T;
}

export interface RequestOptions {
  method?: string;
  /** Sent as JSON. */
  body?: unknown;
  /**
   * Sent as it is instead of `body`: a file or a piece of a recording. Its type goes in
   * `contentType`.
   */
  raw?: Blob | ArrayBuffer | Uint8Array;
  contentType?: string;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  /** Abort after this many milliseconds; overrides the client's own timeout. */
  timeoutMs?: number;
}

export interface ApiClientOptions {
  /** Origin of the API, e.g. `http://localhost:8000`. */
  baseUrl: string;
  /** Added before every relative path. Defaults to `/api/v1`. */
  prefix?: string;
  /** `include` sends the session cookie (the web default). */
  credentials?: RequestCredentials;
  /** Extra headers per request, e.g. a bearer for the staff dev adapter. */
  headers?: () => Record<string, string> | Promise<Record<string, string> | null> | null;
  /** Sent as `X-Client-Version` and `X-Client-Platform` (blueprint 13 §2). */
  clientVersion?: string;
  platform?: "web" | "ios" | "android";
  /**
   * Maps an absolute API path before it is sent. The BFF adapter uses it to send
   * `/api/v1/x` to `/bff/api/x`.
   */
  rewritePath?: (path: string) => string;
  /** Headers added to POST, PUT, PATCH and DELETE only, e.g. the BFF CSRF header. */
  mutationHeaders?: Record<string, string>;
  /** Abort after this many milliseconds. Defaults to 30 s. */
  timeoutMs?: number;
  fetch?: typeof fetch;
}

export interface DownloadedFile {
  blob: Blob;
  /** Undefined when the server did not name the file. */
  name: string | undefined;
}

export interface ApiClient {
  /** A JSON call to `prefix + path`. Resolves with the result; throws `ApiError`. */
  request<T>(path: string, init?: RequestOptions): Promise<T>;
  /** The same call for an absolute API path such as `/api/v1/auth/me` (Orval uses this). */
  requestPath<T>(path: string, init?: RequestOptions): Promise<T>;
  /**
   * A file from `prefix + path` (a PDF, CSV or spreadsheet), with the same headers, CSRF,
   * and errors as `request`, and a 2-minute timeout unless `timeoutMs` says otherwise. `name`
   * is the server's `content-disposition` file name.
   */
  download(path: string, init: RequestOptions & { accept: string }): Promise<DownloadedFile>;
  /** The full URL for a path, for links such as a CSV download. */
  url(path: string): string;
}

/** `VITE_API_BASE_URL` or the local API. */
export function resolveApiBase(value: string | undefined, fallback = "http://localhost:8000"): string {
  return trimTrailingSlashes(value && value.trim() ? value.trim() : fallback);
}

async function readJson(response: Response): Promise<unknown> {
  if (response.status === 204) return undefined;
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

export function createApiClient(options: ApiClientOptions): ApiClient {
  const base = trimTrailingSlashes(options.baseUrl);
  const prefix = options.prefix ?? "/api/v1";
  const doFetch = options.fetch ?? ((...args: Parameters<typeof fetch>) => fetch(...args));

  /** Sends one request; resolves with a successful response, throws `ApiError` otherwise. */
  async function send(path: string, init: RequestOptions, accept: string): Promise<Response> {
    const extra = options.headers ? await options.headers() : {};
    if (extra === null) throw new ApiError(401, "unauthorized", "Sign in to continue.");
    const headers: Record<string, string> = { accept, ...extra, ...init.headers };
    if (init.raw !== undefined) headers["content-type"] = init.contentType || "application/octet-stream";
    else if (init.body !== undefined) headers["content-type"] = "application/json";
    if (options.clientVersion) headers["x-client-version"] = options.clientVersion;
    if (options.platform) headers["x-client-platform"] = options.platform;
    const method = (init.method ?? "GET").toUpperCase();
    if (options.mutationHeaders && !["GET", "HEAD", "OPTIONS"].includes(method)) {
      Object.assign(headers, options.mutationHeaders);
    }
    const target = options.rewritePath ? options.rewritePath(path) : path;

    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), init.timeoutMs ?? options.timeoutMs ?? 30_000);
    const caller = init.signal;
    if (caller) {
      // AbortSignal.any is missing on some engines (Hermes); link the caller's signal by hand.
      if (caller.aborted) timeout.abort();
      else caller.addEventListener("abort", () => timeout.abort(), { once: true });
    }
    const signal = timeout.signal;

    let response: Response;
    try {
      response = await doFetch(`${base}${target}`, {
        method,
        credentials: options.credentials ?? "include",
        headers,
        body: init.raw !== undefined ? (init.raw as BodyInit) : init.body === undefined ? undefined : JSON.stringify(init.body),
        signal,
      });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new ApiError(0, timeout.signal.aborted ? "timeout" : "network", UNREACHABLE_MESSAGE);
    } finally {
      clearTimeout(timer);
    }

    if (!response.ok) {
      const correlationId = response.headers.get("x-request-id") ?? undefined;
      throw errorFromBody(response.status, await readJson(response), { correlationId });
    }
    return response;
  }

  async function requestPath<T>(path: string, init: RequestOptions = {}): Promise<T> {
    const response = await send(path, init, "application/json");
    const correlationId = response.headers.get("x-request-id") ?? undefined;
    return unwrap<T>(response.status, await readJson(response), { correlationId });
  }

  const prefixed = (path: string) => `${prefix}${path.startsWith("/") ? path : `/${path}`}`;

  return {
    request: (path, init) => requestPath(prefixed(path), init),
    requestPath,
    download: async (path, init) => {
      // A file is made on demand (a long report export), so wait longer than for JSON.
      const response = await send(prefixed(path), { timeoutMs: 120_000, ...init }, init.accept);
      const named = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
      return { blob: await response.blob(), name: named?.[1] };
    },
    url: (path) => {
      const full = `${prefix}${path}`;
      return `${base}${options.rewritePath ? options.rewritePath(full) : full}`;
    },
  };
}

/** A message to show a person. The API writes short lower-case phrases; tidy them. */
export function messageOf(error: unknown, fallback = GENERIC_MESSAGE): string {
  if (!(error instanceof ApiError) || !error.message) return fallback;
  return asSentence(error.message);
}

let defaultClient: ApiClient | null = null;

/** Sets the client the generated (Orval) operations use. Each app calls it once at start. */
export function configureApiClient(client: ApiClient): void {
  defaultClient = client;
}

function isBinary(body: unknown): body is Blob | ArrayBuffer | Uint8Array {
  return (
    (typeof Blob !== "undefined" && body instanceof Blob) ||
    body instanceof ArrayBuffer ||
    body instanceof Uint8Array
  );
}

function contentTypeOf(headers: RequestInit["headers"]): string | undefined {
  if (!headers) return undefined;
  if (typeof Headers !== "undefined" && headers instanceof Headers) {
    return headers.get("content-type") ?? undefined;
  }
  const pairs = Array.isArray(headers) ? headers : Object.entries(headers as Record<string, string>);
  return pairs.find(([name]) => name?.toLowerCase() === "content-type")?.[1];
}

/**
 * The Orval mutator: generated operations call this with an absolute API path.
 * See `@connect/api-contracts` and its `orval.config.ts`.
 */
export function contractFetch<T>(url: string, init: RequestInit = {}): Promise<T> {
  if (!defaultClient) {
    throw new Error("configureApiClient() must be called before using generated operations");
  }
  if (isBinary(init.body)) {
    // A piece of a recording or a file goes as it is, with the type the operation gave.
    return defaultClient.requestPath<T>(url, {
      method: init.method,
      raw: init.body,
      contentType: contentTypeOf(init.headers),
      signal: init.signal ?? undefined,
    });
  }
  let body: unknown;
  if (typeof init.body === "string") {
    try {
      body = JSON.parse(init.body) as unknown;
    } catch {
      body = init.body;
    }
  }
  return defaultClient.requestPath<T>(url, {
    method: init.method,
    body,
    signal: init.signal ?? undefined,
  });
}
