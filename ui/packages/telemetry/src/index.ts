/**
 * The front-end telemetry port (blueprint decision 008, chapter 13 §8).
 *
 * `reportError`, `reportVital` and `setContext` redact any field whose name looks like
 * a token, password, authorization, cookie, OTP or secret. Events stay in a short
 * in-memory list and, when a same-origin beacon path is configured, are sent there.
 * No vendor SDK. Never put PHI, prompts or raw PII into an event.
 */

export type TelemetryEvent =
  | { kind: "error"; at: number; name: string; message: string; context: Record<string, unknown> }
  | { kind: "vital"; at: number; name: string; value: number; context: Record<string, unknown> };

const SENSITIVE = /token|password|passwd|authorization|cookie|otp|secret|api[-_]?key|session/i;
const REDACTED = "[redacted]";
const MAX_EVENTS = 50;

let context: Record<string, unknown> = {};
let beaconPath: string | null = null;
const events: TelemetryEvent[] = [];

/** Copies a value with every sensitive key replaced, to a bounded depth. */
export function redact(value: unknown, depth = 0): unknown {
  if (depth > 5) return REDACTED;
  if (Array.isArray(value)) return value.map((item) => redact(item, depth + 1));
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = SENSITIVE.test(key) ? REDACTED : redact(item, depth + 1);
    }
    return out;
  }
  return value;
}

/** Sets where events are posted. Same-origin paths only (e.g. `/telemetry`). */
export function configureTelemetry(options: { beaconPath?: string | null }): void {
  const path = options.beaconPath ?? null;
  beaconPath = path && path.startsWith("/") && !path.startsWith("//") ? path : null;
}

/** Adds fields to every later event: app, version, route, feature. */
export function setContext(fields: Record<string, unknown>): void {
  context = { ...context, ...(redact(fields) as Record<string, unknown>) };
}

function record(event: TelemetryEvent) {
  events.push(event);
  if (events.length > MAX_EVENTS) events.shift();
  if (beaconPath && typeof navigator !== "undefined" && "sendBeacon" in navigator) {
    try {
      navigator.sendBeacon(beaconPath, JSON.stringify(event));
    } catch {
      // Telemetry never breaks the page.
    }
  }
}

export function reportError(error: unknown, extra: Record<string, unknown> = {}): void {
  const name = error instanceof Error ? error.name : "Error";
  const message = error instanceof Error ? error.message : String(error);
  record({
    kind: "error",
    at: Date.now(),
    name,
    message: message.slice(0, 500),
    context: redact({ ...context, ...extra }) as Record<string, unknown>,
  });
}

export function reportVital(name: string, value: number, extra: Record<string, unknown> = {}): void {
  record({
    kind: "vital",
    at: Date.now(),
    name,
    value,
    context: redact({ ...context, ...extra }) as Record<string, unknown>,
  });
}

/** The recent events, newest last. For support diagnostics and tests. */
export function recentEvents(): readonly TelemetryEvent[] {
  return events.slice();
}

/** Clears events and context. Called on sign-out and in tests. */
export function resetTelemetry(): void {
  events.length = 0;
  context = {};
  beaconPath = null;
}
