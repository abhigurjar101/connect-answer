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
  /** "1": run on the generated MSW mocks, no API or BFF (src/mocks/browser.ts). */
  readonly VITE_API_MOCKS?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
