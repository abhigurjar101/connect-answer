import { resolveApiBase } from "@connect/api-client";
import { trimTrailingSlashes } from "@connect/utilities";

/** Runtime settings for marketing-web, from `VITE_*` build variables. */
export const env = {
  apiBaseUrl: resolveApiBase(import.meta.env.VITE_API_BASE_URL),
  /** The client app (main-web): sign-in, registration and the workspace. */
  mainUrl: trimTrailingSlashes(import.meta.env.VITE_MAIN_APP_URL ?? "http://localhost:4174"),
  /** The staff portal (admin-web). */
  adminUrl: trimTrailingSlashes(import.meta.env.VITE_ADMIN_APP_URL ?? "http://localhost:4175"),
  version: import.meta.env.VITE_APP_VERSION ?? "0.1.0",
};
