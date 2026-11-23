import { setContext } from "@connect/telemetry";
import { startWebVitals } from "@connect/telemetry/vitals";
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

setContext({ app: "marketing-web", version: env.version });
startWebVitals();

const router = createRouter();

createRoot(root).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
