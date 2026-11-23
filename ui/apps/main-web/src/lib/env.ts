import { trimTrailingSlashes } from "@connect/utilities";

/**
 * How the browser session is held: the BFF host (Hydra + PKCE) holds the tokens; the app
 * talks to the API through `{VITE_BFF_URL}/bff/api`. `VITE_BFF_URL` is the BFF origin
 * (local: http://localhost:8010); empty means this app's own origin (production). The API
 * has no sign-in of its own any more (decision D32).
 */
export type AuthMode = "bff";

/** Runtime settings for main-web, from `VITE_*` build variables. */
export const env = {
  authMode: "bff" as AuthMode,
  bffUrl: trimTrailingSlashes(import.meta.env.VITE_BFF_URL ?? ""),
  /** The public site (marketing-web). Links to "home" leave this app. */
  marketingUrl: trimTrailingSlashes(import.meta.env.VITE_MARKETING_URL ?? "http://localhost:4173"),
  /** The staff portal (admin-web). */
  adminUrl: trimTrailingSlashes(import.meta.env.VITE_ADMIN_APP_URL ?? "http://localhost:4175"),
  version: import.meta.env.VITE_APP_VERSION ?? "0.1.0",
};

/** Whether to offer staff the Microsoft sign-in link. Staff sign in on admin-web. */
export function staffSignInOffered(): boolean {
  return Boolean(import.meta.env.VITE_ENTRA_TENANT_ID && import.meta.env.VITE_ENTRA_CLIENT_ID);
}
