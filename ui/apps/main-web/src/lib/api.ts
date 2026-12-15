/**
 * The API transport for main-web. No token is ever held in page code:
 * - BFF mode: calls go to `{bff}/bff/api/...` with the BFF's cookie, and every write
 *   carries the CSRF header `X-Connect-Bff: 1`;
 * - cookie mode (fallback): calls go to the API with its own session cookie.
 */
import {
  ApiError,
  configureApiClient,
  createApiClient,
  messageOf,
  type RequestOptions,
} from "@connect/api-client";
import { BFF_CSRF_HEADER, createBffClient } from "@connect/auth-core";

import { env } from "./env";

/** The BFF endpoints (session, Hydra login, logout). */
export const bff = createBffClient({ baseUrl: env.bffUrl });

export const api = createApiClient({
  baseUrl: env.bffUrl,
  credentials: "include",
  // The generated mock handlers answer `/api/v1/...`, so mock mode keeps the API path.
  rewritePath: import.meta.env.VITE_API_MOCKS === "1" ? undefined : bff.rewriteApiPath,
  mutationHeaders: { ...BFF_CSRF_HEADER },
  clientVersion: env.version,
  platform: "web",
});

// Generated operations in @connect/api-contracts use the same client.
configureApiClient(api);

/** One JSON call to `/api/v1{path}` (through the BFF in BFF mode). Throws `ApiError`. */
export function apiCall<T>(path: string, init: RequestOptions = {}): Promise<T> {
  return api.request<T>(path, init);
}

/** Hands the person a downloaded file. */
export function saveBlob(file: { name: string; blob: Blob }) {
  const url = URL.createObjectURL(file.blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export { ApiError, messageOf };
