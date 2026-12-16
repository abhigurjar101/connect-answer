import { defineConfig, loadEnv } from "vite";

import { webApp } from "@connect/config/vite.base.js";

// The MSW service worker is served only in mock mode (VITE_API_MOCKS=1); a normal build
// ships no public files, so the worker never reaches production.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, import.meta.dirname, "VITE_");
  const localApi = env.VITE_LOCAL_API || process.env.VITE_LOCAL_API || "";
  const base = webApp({ port: 4174 });
  return {
    ...base,
    publicDir: env.VITE_API_MOCKS === "1" ? "mocks-public" : false,
    ...(localApi
      ? {
          server: {
            ...base.server,
            proxy: {
              "/bff/api": {
                target: localApi,
                changeOrigin: true,
                rewrite: (path: string) => path.replace(/^\/bff\/api/, "/api/v1"),
              },
              "/bff": {
                target: localApi,
                changeOrigin: true,
              },
              "/api": {
                target: localApi,
                changeOrigin: true,
              },
            },
          },
        }
      : {}),
  };
});
