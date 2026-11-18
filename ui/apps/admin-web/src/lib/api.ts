import { ApiError, createApiClient, messageOf } from "@connect/api-client";

import { env } from "./env";

/**
 * Calls that need no sign-in (e.g. the organization types list). Staff calls go through
 * `useStaff().call`, which adds the staff bearer or the local development headers.
 */
export const publicApi = createApiClient({
  baseUrl: env.apiBaseUrl,
  credentials: "omit",
  clientVersion: env.version,
  platform: "web",
});

export { ApiError, messageOf };
