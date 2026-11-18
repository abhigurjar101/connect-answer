import { resolveApiBase } from "@connect/api-client";
import { trimTrailingSlashes } from "@connect/utilities";

/** Runtime settings for admin-web, from `VITE_*` build variables. */
export const env = {
  apiBaseUrl: resolveApiBase(import.meta.env.VITE_API_BASE_URL),
  marketingUrl: trimTrailingSlashes(import.meta.env.VITE_MARKETING_URL ?? "http://localhost:4173"),
  /** The client app (main-web); staff land on its sign-in page after signing out. */
  mainUrl: trimTrailingSlashes(import.meta.env.VITE_MAIN_APP_URL ?? "http://localhost:4174"),
  version: import.meta.env.VITE_APP_VERSION ?? "0.1.0",
  entra: {
    tenantId: import.meta.env.VITE_ENTRA_TENANT_ID ?? "",
    clientId: import.meta.env.VITE_ENTRA_CLIENT_ID ?? "",
    apiScope: import.meta.env.VITE_ENTRA_API_SCOPE ?? "",
  },
};
