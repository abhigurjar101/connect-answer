import { defineConfig, loadEnv } from "vite";

import { webApp } from "@connect/config/vite.base.js";

// The MSW service worker is served only in mock mode (VITE_API_MOCKS=1); a normal build
// ships no public files, so the worker never reaches production.
export default defineConfig(({ mode }) => ({
  ...webApp({ port: 4174 }),
  publicDir: loadEnv(mode, import.meta.dirname, "VITE_").VITE_API_MOCKS === "1" ? "mocks-public" : false,
}));
