/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "bff" (default) or "cookie". */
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
