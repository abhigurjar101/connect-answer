import { createQueryClient } from "@connect/cache-policy";
import { setContext } from "@connect/telemetry";
import { startWebVitals } from "@connect/telemetry/vitals";
import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "react-router";

import "./app/app.css";
import { createRouter } from "./app/router";
import { env } from "./lib/env";

const root = document.querySelector("#root");
if (!root) {
  throw new Error("root element is missing");
}

setContext({ app: "admin-web", version: env.version });
startWebVitals();

const queryClient = createQueryClient();
const router = createRouter();

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
