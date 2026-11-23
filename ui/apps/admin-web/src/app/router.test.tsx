import { SendTo } from "@connect/ui-web";
import type { ReactElement } from "react";
import type { RouteObject } from "react-router";
import { describe, expect, it } from "vitest";

import { env } from "../lib/env";
import { routes } from "./router";

const top = (routes[0]?.children ?? []) as RouteObject[];
const at = (path: string) => top.find((route) => route.path === path)?.element as ReactElement<{ origin: string }>;

describe("admin-web routes", () => {
  it("sends client paths to main-web instead of the staff portal", () => {
    for (const path of ["/app", "/app/*", "/login", "/register", "/accept-invite"]) {
      expect(at(path).type).toBe(SendTo);
      expect(at(path).props.origin).toBe(env.mainUrl);
    }
  });
});
