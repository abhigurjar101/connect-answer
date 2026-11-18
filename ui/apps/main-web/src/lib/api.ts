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

export const api =
  env.authMode === "bff"
    ? createApiClient({
        baseUrl: env.bffUrl,
        credentials: "include",
        rewritePath: bff.rewriteApiPath,
        mutationHeaders: { ...BFF_CSRF_HEADER },
        clientVersion: env.version,
        platform: "web",
      })
    : createApiClient({
        baseUrl: env.apiBaseUrl,
        credentials: "include",
        clientVersion: env.version,
        platform: "web",
      });

// Generated operations in @connect/api-contracts use the same client.
configureApiClient(api);

/** One JSON call to `/api/v1{path}` (through the BFF in BFF mode). Throws `ApiError`. */
export function apiCall<T>(path: string, init: RequestOptions = {}): Promise<T> {
  return api.request<T>(path, init);
}

export { ApiError, messageOf };
