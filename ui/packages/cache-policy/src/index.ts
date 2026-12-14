/**
 * Client cache policy (blueprint decision 003, chapter 13 §3).
 *
 * - TanStack Query's in-memory cache is the default. Nothing is persisted by default.
 * - Query keys are built here, scoped by tenant, so a tenant switch can drop them all.
 * - Sign-out and tenant switch clear every query.
 * - Browser storage is allowed only for the presentation preferences on the allowlist.
 *   Tokens, prompts, completions, OTPs and permissions never go there.
 */
import { QueryClient, type QueryKey } from "@tanstack/react-query";

const MINUTE = 60_000;

/** How long each kind of data stays fresh. */
export const freshness = {
  reference: 30 * MINUTE,
  config: 5 * MINUTE,
  branding: 15 * MINUTE,
  /** Permission snapshots are re-fetched at least every 30 s of use and never persisted. */
  permissions: 30_000,
  /** Grid rows and lists: short-lived. */
  list: 15_000,
  detail: 30_000,
} as const;

export type Freshness = keyof typeof freshness;

/** A query key scoped to a tenant (or `"platform"` for staff and public data). */
export function tenantKey(tenant: string, ...parts: unknown[]): QueryKey {
  return ["tenant", tenant, ...parts];
}

/** Lookup key shape from 13 §3: `['reference', tenantId, locale, namespace]`. */
export function referenceKey(tenant: string, locale: string, namespace: string): QueryKey {
  return ["reference", tenant, locale, namespace];
}

/** Retry only reads, and never on a client error (4xx). */
function shouldRetry(failureCount: number, error: unknown): boolean {
  const status = (error as { status?: unknown } | null)?.status;
  if (typeof status === "number" && status >= 400 && status < 500) return false;
  return failureCount < 2;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: freshness.list,
        gcTime: 5 * MINUTE,
        retry: shouldRetry,
        refetchOnWindowFocus: true,
      },
      mutations: { retry: false },
    },
  });
}

/** Sign-out: drop every cached query, in flight or not. */
export function clearOnSignOut(client: QueryClient): void {
  void client.cancelQueries();
  client.clear();
}

/**
 * Tenant switch is a full session change: nothing from the old tenant survives. Every query
 * goes, not only `tenantKey` ones, because many keys (e.g. `["classic", …]`) carry no tenant.
 */
export function clearTenant(client: QueryClient): void {
  clearOnSignOut(client);
}

/** The only keys page code may keep in `localStorage` (presentation preferences). */
export const STORAGE_ALLOWLIST = ["connect.theme", "connect.density"] as const;
export type StorageKey = (typeof STORAGE_ALLOWLIST)[number];

export function readPreference(key: StorageKey): string | null {
  try {
    return globalThis.localStorage?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

export function writePreference(key: StorageKey, value: string): void {
  if (!(STORAGE_ALLOWLIST as readonly string[]).includes(key)) return;
  try {
    globalThis.localStorage?.setItem(key, value);
  } catch {
    // Storage can be unavailable (private windows); preferences are optional.
  }
}
