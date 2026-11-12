import { describe, expect, it } from "vitest";

import { joinUrl } from "./index";

describe("joinUrl", () => {
  it("joins a base and a path once", () => {
    expect(joinUrl("http://localhost:8000/", "/api/v1/tenants")).toBe(
      "http://localhost:8000/api/v1/tenants",
    );
  });
});
