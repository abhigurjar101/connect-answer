/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
  /** "bff" (default) or "cookie". */
  readonly VITE_AUTH_MODE?: string;
  /** BFF origin, e.g. http://localhost:8010. Empty: this app's own origin. */
  readonly VITE_BFF_URL?: string;
  readonly VITE_MARKETING_URL?: string;
  readonly VITE_ADMIN_APP_URL?: string;
  readonly VITE_APP_VERSION?: string;
  readonly VITE_ENTRA_TENANT_ID?: string;
  readonly VITE_ENTRA_CLIENT_ID?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
