import { defineConfig } from "vite";

import { webApp } from "@connect/config/vite.base.js";

export default defineConfig(webApp({ port: 4173 }));
