import { setContext } from "@connect/telemetry";
import { startWebVitals } from "@connect/telemetry/vitals";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";

import "./app/app.css";
import { AppProviders } from "./app/providers";
import { createRouter } from "./app/router";
import { env } from "./lib/env";

const root = document.querySelector("#root");
if (!root) {
  throw new Error("root element is missing");
}

// Read import.meta.env here, not through `env`, so a normal build drops the mocks entirely.
if (import.meta.env.VITE_API_MOCKS === "1") await (await import("./mocks/browser")).startMocks();

setContext({ app: "main-web", version: env.version });
startWebVitals();

const router = createRouter();

createRoot(root).render(
  <StrictMode>
    <AppProviders>
      <RouterProvider router={router} />
    </AppProviders>
  </StrictMode>,
);
