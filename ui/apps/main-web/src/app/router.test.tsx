import { SendTo } from "@connect/ui-web";
import type { ReactElement } from "react";
import type { RouteObject } from "react-router";
import { describe, expect, it } from "vitest";

import { env } from "../lib/env";
import { routes } from "./router";

const top = (routes[0]?.children ?? []) as RouteObject[];
const at = (path: string) => top.find((route) => route.path === path)?.element as ReactElement<{ origin: string }>;

describe("main-web routes", () => {
  it("sends /admin to the staff portal instead of the workspace", () => {
    for (const path of ["/admin", "/admin/*"]) {
      expect(at(path).type).toBe(SendTo);
      expect(at(path).props.origin).toBe(env.adminUrl);
    }
  });
});
