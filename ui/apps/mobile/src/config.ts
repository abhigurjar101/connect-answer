import { resolveApiBase } from "@connect/api-client";

/** Runtime settings for the mobile app, from `app.json` → `expo.extra`. */
export interface MobileConfig {
  apiBaseUrl: string;
  version: string;
}

export function readConfig(extra: Record<string, unknown> | undefined, version: string | undefined): MobileConfig {
  const base = typeof extra?.apiBaseUrl === "string" ? extra.apiBaseUrl : undefined;
  return { apiBaseUrl: resolveApiBase(base), version: version ?? "0.1.0" };
}
